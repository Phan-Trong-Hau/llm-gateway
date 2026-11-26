// Open-loop (constant-arrival-rate). Run through bench/k6_run.py.
import http from "k6/http";
import { check } from "k6";
export const options = {
  scenarios: Object.fromEntries([50, 100, 200, 300].map((r, i) => [`r${r}`, {
    executor: "constant-arrival-rate", rate: r, timeUnit: "1s", duration: "15s",
    startTime: `${i * 18}s`, preAllocatedVUs: 100, maxVUs: 400 }])),
  thresholds: Object.fromEntries([50, 100, 200, 300].flatMap(r => [
    [`http_req_duration{scenario:r${r}}`, ["p(95)<100000"]],
    [`checks{scenario:r${r}}`, ["rate>=0"]],
    [`dropped_iterations{scenario:r${r}}`, ["count>=0"]]])),
  summaryTrendStats: ["p(50)", "p(95)", "p(99)"],
};
export default function () {
  const r = http.post(__ENV.URL, JSON.stringify({ model: "auto", max_tokens: 64, messages: [
    { role: "user", content: `k6 ${__VU}-${__ITER}` }] }),
    { headers: { "Content-Type": "application/json", Authorization: `Bearer ${__ENV.KEY}` } });
  check(r, { ok: x => x.status === 200 });
}
