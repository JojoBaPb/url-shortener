// Load test with k6 (https://k6.io): the standard tool for this job.
//
//   k6 run loadtest/k6_redirects.js
//   k6 run -e BASE_URL=https://your-server.example loadtest/k6_redirects.js
//
// It creates 50 links, then sends a steady 500 redirects per second for one minute.
// The run FAILS if the 95th-percentile response time goes over 50 ms or more than
// 1% of requests fail, so you can use it in CI to catch performance regressions.
//
// Note: links are created in setup(); set CREATE_RATE_LIMIT_PER_MINUTE high enough
// (or 0) on the server you test, or setup() will hit the rate limit.

import http from "k6/http";
import { check } from "k6";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";

export const options = {
  scenarios: {
    redirects: {
      executor: "constant-arrival-rate",
      rate: 500,
      timeUnit: "1s",
      duration: "1m",
      preAllocatedVUs: 50,
      maxVUs: 200,
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<50"],
    http_req_failed: ["rate<0.01"],
  },
};

export function setup() {
  const keys = [];
  for (let n = 0; n < 50; n++) {
    const response = http.post(
      `${BASE_URL}/api/links`,
      JSON.stringify({ target_url: `https://example.com/k6/${n}` }),
      { headers: { "Content-Type": "application/json" } },
    );
    keys.push(response.json("key"));
  }
  return { keys };
}

export default function (data) {
  const key = data.keys[Math.floor(Math.random() * data.keys.length)];
  // redirects: 0 = measure OUR response, don't go on to fetch example.com
  const response = http.get(`${BASE_URL}/${key}`, { redirects: 0 });
  check(response, { "is a 302 redirect": (r) => r.status === 302 });
}
