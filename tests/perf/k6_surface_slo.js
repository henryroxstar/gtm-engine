// PRD-102 ER-R5.5 / ER-T14: Hermetic 50-workspace REST / SSE / MCP latency SLO gate.
// Runs inside grafana/k6:0.57.0 via scripts/run_perf_bench.sh (local perf stack only).

import http from "k6/http";
import { check, sleep } from "k6";
import { Trend, Rate } from "k6/metrics";

const API_BASE = (__ENV.API_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const MCP_BASE = (__ENV.MCP_BASE_URL || "http://127.0.0.1:8001").replace(/\/$/, "");
const GW_SECRET = __ENV.MCP_GATEWAY_SECRET || "perf-gateway-secret";
const NUM_WORKSPACES = parseInt(__ENV.PERF_WORKSPACES || "50", 10);
const INJECT_DELAY_MS = parseInt(__ENV.INJECT_DELAY_MS || "0", 10);
const SMOKE = (__ENV.PERF_SMOKE || "1") === "1";

const packsTrend = new Trend("packs_ms", true);
const runsCreateTrend = new Trend("runs_create_ms", true);
const sseSnapshotTrend = new Trend("sse_snapshot_ms", true);
const mcpRpcTrend = new Trend("mcp_rpc_ms", true);
const healthOk = new Rate("health_ok");

export const options = {
  scenarios: {
    surfaces: {
      executor: "constant-vus",
      vus: SMOKE ? 10 : 25,
      duration: SMOKE ? "15s" : "60s",
    },
  },
  thresholds: {
    packs_ms: ["p(95)<150"],
    runs_create_ms: ["p(95)<250"],
    sse_snapshot_ms: ["p(95)<200"],
    mcp_rpc_ms: ["p(95)<200"],
    http_req_failed: ["rate<0.001"],
    health_ok: ["rate==1.0"],
  },
};

function onboardProfile(hdrs, idx) {
  const companyName = `Perf Bench Co ${idx}`;
  const ingest = http.post(
    `${API_BASE}/v1/onboard`,
    JSON.stringify({
      source_type: "text",
      source: `${companyName}\nFictional B2B SaaS company for hermetic perf benchmarking.\n`,
    }),
    { headers: hdrs },
  );
  if (ingest.status !== 202) {
    throw new Error(`POST /v1/onboard failed for ws ${idx}: status=${ingest.status}`);
  }
  let job = ingest.json();
  const jobId = job && job.job_id;
  for (let attempt = 0; attempt < 40 && job && (job.status === "pending" || job.status === "running"); attempt++) {
    sleep(0.1);
    const poll = http.get(`${API_BASE}/v1/onboard/jobs/${jobId}`, { headers: hdrs });
    if (poll.status !== 200) {
      throw new Error(`GET /v1/onboard/jobs/${jobId} failed: status=${poll.status}`);
    }
    job = poll.json();
  }
  if (!job || job.status !== "succeeded" || !job.result || !job.result.draft_id || !job.result.slug) {
    throw new Error(`onboard job ${jobId} did not succeed: ${JSON.stringify(job)}`);
  }
  const promo = http.post(
    `${API_BASE}/v1/onboard/${job.result.draft_id}/promote`,
    JSON.stringify({ confirmed_company_name: companyName }),
    { headers: hdrs },
  );
  if (promo.status !== 200 && promo.status !== 201) {
    throw new Error(`POST /v1/onboard/${job.result.draft_id}/promote failed: status=${promo.status}`);
  }
  return job.result.slug;
}

export function setup() {
  const workspaces = [];
  const stamp = Date.now();
  for (let i = 0; i < NUM_WORKSPACES; i++) {
    const email = `perf-ws-${stamp}-${i}@perf.example`;
    const reg = http.post(
      `${API_BASE}/v1/auth/register`,
      JSON.stringify({ email, password: "PerfTestPassword!2026" }),
      { headers: { "Content-Type": "application/json" } },
    );
    if (reg.status === 200 || reg.status === 201) {
      const body = reg.json();
      if (body && body.access_token) {
        const hdrs = {
          Authorization: `Bearer ${body.access_token}`,
          "Content-Type": "application/json",
        };
        const profileName = onboardProfile(hdrs, i);
        let apiKey = null;
        const keyResp = http.post(
          `${API_BASE}/v1/api-keys`,
          JSON.stringify({ name: `perf-key-${i}` }),
          { headers: hdrs },
        );
        if (keyResp.status === 200 || keyResp.status === 201) {
          const kb = keyResp.json();
          apiKey = (kb && (kb.key || kb.api_key || kb.secret)) || null;
        }
        workspaces.push({ token: body.access_token, profile: profileName, apiKey, idx: i });
      }
    }
  }
  if (workspaces.length < NUM_WORKSPACES) {
    throw new Error(
      `setup seeded only ${workspaces.length}/${NUM_WORKSPACES} isolated workspaces`,
    );
  }
  return { workspaces };
}

export default function (data) {
  const ws = data.workspaces[(__VU + __ITER) % data.workspaces.length];
  const authHeaders = {
    Authorization: `Bearer ${ws.token}`,
    "Content-Type": "application/json",
  };

  if (INJECT_DELAY_MS > 0) {
    sleep(INJECT_DELAY_MS / 1000.0);
  }

  // 1. REST GET /v1/packs
  const packsResp = http.get(`${API_BASE}/v1/packs?profile_name=${ws.profile}`, {
    headers: authHeaders,
  });
  packsTrend.add(packsResp.timings.duration + INJECT_DELAY_MS);
  check(packsResp, { "packs 200": (r) => r.status === 200 });

  // 2. REST POST /v1/runs (fake-runs stack with active onboarded profile; free-tier pack)
  const runResp = http.post(
    `${API_BASE}/v1/runs`,
    JSON.stringify({
      profile_name: ws.profile,
      pack: "solution-architecture",
      variant: "solution-architecture",
      inputs: { account: `Acme Cloud ${ws.idx}` },
    }),
    { headers: authHeaders },
  );
  runsCreateTrend.add(runResp.timings.duration + INJECT_DELAY_MS);
  check(runResp, {
    "runs create accepted": (r) => r.status === 200 || r.status === 201 || r.status === 202,
  });

  // 3. SSE snapshot TTFB (when run created)
  if (runResp.status === 200 || runResp.status === 201 || runResp.status === 202) {
    const runId = runResp.json("run_id") || runResp.json("id");
    if (runId) {
      const sseResp = http.get(`${API_BASE}/v1/runs/${runId}/stream`, {
        headers: { Authorization: `Bearer ${ws.token}`, Accept: "text/event-stream" },
        timeout: "2s",
      });
      sseSnapshotTrend.add(sseResp.timings.waiting + INJECT_DELAY_MS);
    }
  }

  // 4. MCP POST /mcp (Streamable HTTP with X-Gateway-Secret; exercises tools/call dispatch when keyed)
  const mcpHeaders = {
    "Content-Type": "application/json",
    Accept: "application/json, text/event-stream",
    "X-Gateway-Secret": GW_SECRET,
  };
  if (ws.apiKey) {
    mcpHeaders.Authorization = `Bearer ${ws.apiKey}`;
  }
  const mcpPayload = ws.apiKey
    ? {
        jsonrpc: "2.0",
        id: 1,
        method: "tools/call",
        params: {
          name: "dispatch",
          arguments: {
            pack: "solution-architecture",
            variant: "solution-architecture",
            inputs: { account: `Acme MCP ${ws.idx}` },
            wait_seconds: 5,
          },
        },
      }
    : { jsonrpc: "2.0", id: 1, method: "tools/list", params: {} };
  const mcpResp = http.post(`${MCP_BASE}/mcp`, JSON.stringify(mcpPayload), {
    headers: mcpHeaders,
  });
  mcpRpcTrend.add(mcpResp.timings.duration + INJECT_DELAY_MS);
  check(mcpResp, { "mcp rpc 200": (r) => r.status === 200 });

  // 5. Health survival under load
  const apiH = http.get(`${API_BASE}/health`);
  const mcpH = http.get(`${MCP_BASE}/health`);
  healthOk.add(apiH.status === 200 && mcpH.status === 200);
}
