import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bench.pii.data import make
from gateway.pii import Detector, Restorer, StreamRedactor, Vault, mask
from gateway.pii.rules import find, luhn, tax_ok


@pytest.mark.parametrize("text,label", [
    ("0912345678", "PHONE"), ("+84 912 345 678", "PHONE"), ("024 3825 1234", "PHONE"),
    ("001099012345", "CCCD"), ("CMND: 123456789", "CCCD"), ("4111 1111 1111 1111", "CARD"),
    ("MST 0100109106", "TAX"), ("0100109106-001", "TAX"), ("stk: 19001234567", "BANK"),
    ("B1234567", "PASSPORT"), ("51F-123.45", "PLATE"), ("a.b@c.vn", "EMAIL")])
def test_each_type(text, label):
    assert [s[2] for s in find(text)] == [label]


@pytest.mark.parametrize("text", [
    "năm 2024", "1.234.567.890 đồng", "4111 1111 1111 1112", "10.0.19045", "2024110900123",
    "không có gì", "x=12345", "ISBN 9786041234567"])
def test_not_pii(text):
    assert find(text) == []


def test_cccd_and_phone_are_not_confused():
    assert [s[2] for s in find("001099012345 0912345678")] == ["CCCD", "PHONE"]
    assert [s[2] for s in find("038099012345")] == ["CCCD"]  # contains a phone-like prefix


def test_checksums():
    assert luhn("4111111111111111") and not luhn("4111111111111112")
    assert tax_ok("0100109106") and not tax_ok("0100109107")


TEXT = ("Alo, gọi 0912 345 678 hoặc mail a.b+c@mail.vn. CCCD 001099012345, stk: 19001234567, "
        "thẻ 4111 1111 1111 1111; MST 0100109106-001\nxe 51F-123.45 hộ chiếu B1234567 xong.")


def stream(chunks):
    r = StreamRedactor()
    return "".join([*(r.feed(c) for c in chunks), r.feed("", True)])


def test_split_at_every_position_and_pair():
    want = mask(TEXT)
    for i in range(len(TEXT) + 1):
        assert stream([TEXT[:i], TEXT[i:]]) == want, i
    for i in range(0, len(TEXT), 3):
        for j in range(i, len(TEXT), 5):
            assert stream([TEXT[:i], TEXT[i:j], TEXT[j:]]) == want
    assert stream(TEXT) == want


@settings(max_examples=1500, deadline=None)
@given(st.integers(0, 10**6))
def test_random_texts_and_random_chunking(seed):
    rng = random.Random(seed)
    parts = [rng.choice(["0912345678", "0912 345 678", "a@b.vn", "001099012345", "stk 123456789",
                         "xin chào", "12", "345 678", "mst 0100109106", "\n", "51F-123.45", "Ă",
                         "4111-1111-1111-1111", "tài khoản", "của tôi là", "x" * 30, "+84"])
             for _ in range(rng.randrange(1, 25))]
    text = rng.choice([" ", " ", ", ", "\n", ": "]).join(parts)
    chunks, at = [], 0
    while at < len(text):
        n = rng.randrange(1, 12)
        chunks.append(text[at:at + n])
        at += n
    assert stream(chunks) == mask(text)


def test_long_text_without_spaces_is_released_and_still_masked():
    t = "x" * 5000 + " a@b.vn 0912345678"
    assert stream([t[i:i + 7] for i in range(0, len(t), 7)]) == mask(t)
    r = StreamRedactor()
    for _ in range(1000):
        r.feed("1234567")
        assert len(r.buf) <= r.MAX_HOLD


def test_plain_words_are_not_delayed_more_than_a_word():
    r = StreamRedactor()
    assert r.feed("xin chào bạn ") == "xin chào bạn "
    assert r.feed("gọi 0912") == "gọi "
    assert StreamRedactor().feed("1, 2, 3, ") == "1, 2, 3, "


def test_vault_round_trip_collisions_and_clear():
    v = Vault(Detector())
    m = v.mask("[PHONE_7] 0912345678 và 0912345678 a@b.vn")
    assert m == "[PHONE_7] [PHONE_8] và [PHONE_8] [EMAIL_9]"
    r = Restorer(v, True)
    out = "".join(r.feed(c) for c in m) + r.feed("", True)
    assert out == "[PHONE_7] 0912345678 và 0912345678 a@b.vn"
    v.clear()
    assert not v.fwd and not v.rev


@settings(max_examples=100, deadline=None)
@given(st.text(alphabet="ab []_PHONE1", max_size=40), st.lists(st.integers(1, 7), min_size=1))
def test_restorer_equals_whole_text_for_any_chunking(text, sizes):
    v = Vault(Detector())
    v.mask("0912345678")
    whole = Restorer(v, True).feed(text, True)
    r, out, at, i = Restorer(v, True), "", 0, 0
    while at < len(text):
        out += r.feed(text[at:at + sizes[i % len(sizes)]])
        at, i = at + sizes[i % len(sizes)], i + 1
    assert out + r.feed("", True) == whole


def test_restore_inside_json_is_escaped():
    v = Vault(Detector())
    v.rev["[NAME_1]"] = 'a"b'
    assert Restorer(v, True, True).feed('{"n":"[NAME_1]"}', True) == '{"n":"a\\"b"}'


def test_splits_share_no_template_value_or_name():
    from bench.pii.data import GIVEN, STREET, T
    for d in (T, GIVEN, STREET):
        a, b, c = (set(d[k]) for k in ("train", "valid", "test"))
        assert not (a & b or a & c or b & c)


def test_dataset_is_reproducible():
    assert make("test", 50, 1) == make("test", 50, 1)


def test_tagger_finds_names_the_rules_cannot():
    d = Detector.default()
    assert "NAME" in [s[2] for s in d.find("Tôi tên là Nguyễn Văn An, cần hỗ trợ.")]
    assert d.find("Hãy viết một bài thơ về mùa thu.") == []


def test_deny_list_across_any_split():
    from gateway.pii import DenyList
    t = "mã là ZK-7731-QX nhé ZK-7731-QX"
    for i in range(len(t) + 1):
        d = DenyList(["ZK-7731-QX"])
        assert d.feed(t[:i]) + d.feed(t[i:]) + d.feed("", True) == \
            "mã là [REDACTED] nhé [REDACTED]"
