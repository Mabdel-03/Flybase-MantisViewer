import { expect, test, type Page, type Route } from "@playwright/test";
import path from "node:path";

const screenshotDir = path.resolve(process.cwd(), "../../docs/screenshots");
const createdAt = "2026-07-20T14:30:00Z";

const dataset = {
  dataset_id: "ds_demo", name: "Fly aging atlas", organism: "drosophila", assay: "snRNA-seq",
  status: "available", n_obs: 566254, n_vars: 15992, default_color: "cell_type",
  source_processing_job_id: "job_demo", created_at: createdAt,
};

const profile = {
  analysis_h5ad_available: true, organism: "drosophila", gene_id_namespace: "flybase_gene",
  fingerprint: "demo-sha256", n_obs: 566254, n_vars: 15992,
  count_sources: [{ name: "layers/counts", shape: [566254, 15992], dtype: "int32", integer_like: true }],
  valid_count_sources: ["layers/counts"],
  obs_fields: [
    { name: "donor_id", kind: "categorical", missing_count: 0, unique_count: 48, values: [] },
    { name: "cell_type", kind: "categorical", missing_count: 0, unique_count: 4, values: ["Neuron", "Glia", "Muscle", "Fat body"] },
    { name: "condition", kind: "categorical", missing_count: 0, unique_count: 2, values: ["Control", "Exposed"] },
    { name: "age", kind: "numeric", missing_count: 0, unique_count: 4, values: ["5", "15", "30", "50"] },
    { name: "sex", kind: "categorical", missing_count: 0, unique_count: 2, values: ["Female", "Male"] },
    { name: "batch", kind: "categorical", missing_count: 0, unique_count: 3, values: ["A", "B", "C"] },
  ],
  sample_key_candidates: ["donor_id"], cell_type_key_candidates: ["cell_type"],
  cell_type_values: ["Neuron", "Glia", "Muscle", "Fat body"], errors: [],
};

const capabilities = [
  { type: "deg", title: "Differential Expression", description: "Test donor-level pseudobulk gene expression across conditions.", requires_counts: true, resource_kind: null, default_profile: "analysis_deg", stages: ["pseudobulk", "deseq2", "summarize"], result_views: ["primary", "volcano", "heatmap"], min_samples: 6 },
  { type: "cell_type_proportion", title: "Cell Type Proportion", description: "Test changes in cell-type composition with uncertainty-aware models.", requires_counts: false, resource_kind: null, default_profile: "analysis_proportion", stages: ["aggregate", "sccomp", "summarize"], result_views: ["primary", "composition", "diagnostics"], min_samples: 20 },
  { type: "tf_activity", title: "Transcription Factor Activity", description: "Infer TF activity and test donor-level phenotype associations.", requires_counts: true, resource_kind: "tf_network", default_profile: "analysis_tf", stages: ["pseudobulk", "activity", "associate", "summarize"], result_views: ["primary", "activity", "heatmap"], min_samples: 5 },
  { type: "regulon", title: "Regulon Analysis", description: "Build or reuse regulons, score activity, and test donor-level associations.", requires_counts: true, resource_kind: "cistarget", default_profile: "analysis_regulon", stages: ["micropool", "grnboost2", "cistarget", "aucell", "associate", "summarize"], result_views: ["primary", "regulons", "activity"], min_samples: 10 },
];

const baseSpec = {
  dataset_id: dataset.dataset_id,
  mapping: { count_source: "layers/counts", sample_key: "donor_id", cell_type_key: "cell_type" },
  model: {
    variable: { source: "obs", column: "condition" }, variable_kind: "categorical", variable_transform: "none",
    contrast: { reference: "Control", levels: ["Exposed"] }, covariates: [{ source: "obs", column: "age" }],
    categorical_references: {}, type_overrides: {}, filters: [], strata: [], interactions: [], selected_cell_types: [],
    missing_policy: "complete_case", scale_continuous_covariates: true, fdr_threshold: 0.05,
  },
};

const runTitles = {
  deg: "Exposure differential expression",
  cell_type_proportion: "Exposure composition shift",
  tf_activity: "Exposure TF activity",
  regulon: "Exposure regulon activity",
} as const;

type RunType = keyof typeof runTitles;

function runFor(type: RunType, status = "succeeded") {
  const options = type === "deg"
    ? { type, min_cells_per_sample: 20, min_samples_per_group: 3, min_gene_total_count: 10 }
    : type === "cell_type_proportion"
      ? { type, test_variability: false, min_samples: 20, mcmc_seed: 42 }
      : type === "tf_activity"
        ? { type, resource_id: "resource_tf", method: "mlm", min_targets: 5, min_samples: 5 }
        : { type, mode: "build", resource_id: "resource_cis", pool_size: 50, num_workers: 20, min_samples: 10 };
  return {
    analysis_run_id: `run_${type}`, dataset_id: dataset.dataset_id, name: runTitles[type], analysis_type: type,
    status, spec: { ...baseSpec, analysis_type: type, options }, current_stage: status === "running" ? "deseq2" : "complete",
    slurm_jobs: [{ stage: "analysis", slurm_id: "28419362", array_spec: "0-3" }], retry_count: 0,
    result_summary: status === "succeeded" ? { tested_features: type === "deg" ? 15992 : 42, significant_features: type === "deg" ? 238 : 7, samples: 48 } : {},
    failure_summary: null, created_at: createdAt, started_at: "2026-07-20T14:31:00Z",
    finished_at: status === "succeeded" ? "2026-07-20T15:02:00Z" : null,
  };
}

const resultRows: Record<RunType, Record<string, string | number>[]> = {
  deg: [
    { feature: "Eip75B", cell_type: "Neuron", stratum: "all", effect: 2.41, statistic: 7.2, pvalue: 2.1e-9, padj: 3.2e-5, n_samples: 48 },
    { feature: "Hsp70Aa", cell_type: "Glia", stratum: "all", effect: 1.73, statistic: 5.8, pvalue: 8.4e-7, padj: 0.0012, n_samples: 47 },
    { feature: "foxo", cell_type: "Fat body", stratum: "all", effect: -1.31, statistic: -4.9, pvalue: 5.7e-6, padj: 0.009, n_samples: 48 },
  ],
  cell_type_proportion: [
    { feature: "Glia", cell_type: "Glia", stratum: "all", effect: 0.18, statistic: 4.7, pvalue: 1.2e-5, padj: 0.0008, n_samples: 48 },
    { feature: "Neuron", cell_type: "Neuron", stratum: "all", effect: -0.14, statistic: -3.9, pvalue: 0.0002, padj: 0.004, n_samples: 48 },
  ],
  tf_activity: [
    { feature: "Hr96", cell_type: "Fat body", stratum: "all", effect: 1.82, statistic: 6.1, pvalue: 1.4e-8, padj: 0.00002, n_samples: 48 },
    { feature: "foxo", cell_type: "Neuron", stratum: "all", effect: -0.93, statistic: -3.8, pvalue: 0.0004, padj: 0.011, n_samples: 48 },
  ],
  regulon: [
    { feature: "Eip75B(+)", cell_type: "Neuron", stratum: "all", effect: 1.46, statistic: 5.4, pvalue: 7.3e-7, padj: 0.0003, n_samples: 48 },
    { feature: "foxo(+)", cell_type: "Fat body", stratum: "all", effect: -1.17, statistic: -4.2, pvalue: 0.00008, padj: 0.006, n_samples: 48 },
  ],
};

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

async function installApiFixture(page: Page) {
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const pathname = url.pathname;
    if (pathname === "/api/datasets") return json(route, [{ ...dataset, analysis_profile: profile }]);
    if (pathname === `/api/datasets/${dataset.dataset_id}/analysis-profile`) return json(route, profile);
    if (pathname === `/api/datasets/${dataset.dataset_id}/metadata`) return json(route, []);
    if (pathname === "/api/analysis/capabilities") return json(route, capabilities);
    if (pathname === "/api/analysis/resources") return json(route, [
      { analysis_resource_id: "resource_tf", name: "Fly orthology TF network", kind: "tf_network", organism: "drosophila", gene_id_namespace: "flybase_gene", version: "2026.1", status: "available" },
      { analysis_resource_id: "resource_cis", name: "dm6 cisTarget", kind: "cistarget", organism: "drosophila", gene_id_namespace: "flybase_gene", version: "r6.02", status: "available" },
    ]);
    if (pathname === "/api/analysis/caches") return json(route, []);
    if (pathname === "/api/analysis/runs") return json(route, Object.keys(runTitles).map((type) => runFor(type as RunType)));
    if (pathname === "/api/analysis/preflight") return json(route, {
      valid: true, errors: [], warnings: [{ code: "small_stratum", message: "One cell-type task has fewer than 10 donors.", field: null }],
      summary: { n_samples: 48, n_cell_types: 4, task_count: 4, resource_profile: "analysis_deg" },
      stages: [{ name: "pseudobulk", profile: "analysis_deg" }, { name: "deseq2", profile: "analysis_deg" }, { name: "summarize", profile: "analysis_summary" }], cache_hits: [],
    });
    const runMatch = pathname.match(/^\/api\/analysis\/runs\/run_(deg|cell_type_proportion|tf_activity|regulon)(.*)$/);
    if (runMatch) {
      const type = runMatch[1] as RunType; const suffix = runMatch[2];
      if (suffix === "/events") return json(route, { events: [
        { analysis_event_id: "event_1", timestamp: "2026-07-20T14:31:00Z", level: "info", stage: "queued", message: "Run submitted to Engaging", payload: {} },
        { analysis_event_id: "event_2", timestamp: "2026-07-20T14:34:00Z", level: "info", stage: "deseq2", message: "Processing 4 cell-type tasks", payload: {} },
      ] });
      if (suffix === "/artifacts") return json(route, [
        { artifact_id: `plot_${type}`, kind: "plot_png", display_name: "Overview plot", size_bytes: 84231, sha256: "demo" },
        { artifact_id: `results_${type}`, kind: "result_csv", display_name: "Normalized results (CSV)", size_bytes: 182431, sha256: "demo" },
        { artifact_id: `manifest_${type}`, kind: "manifest", display_name: "Complete manifest", size_bytes: 8214, sha256: "demo" },
      ]);
      if (suffix.startsWith("/results/")) {
        const rows = resultRows[type]; return json(route, { columns: Object.keys(rows[0]), rows, total: rows.length });
      }
      if (!suffix) return json(route, runFor(type, type === "deg" && url.searchParams.get("monitor") === "1" ? "running" : "succeeded"));
    }
    if (pathname.startsWith("/api/artifacts/")) {
      return route.fulfill({ contentType: "image/svg+xml", body: plotSvg(pathname) });
    }
    return json(route, { detail: `No fixture for ${request.method()} ${pathname}` }, 404);
  });
}

function plotSvg(label: string) {
  const title = label.includes("proportion") ? "Composition effect" : label.includes("tf_activity") ? "TF activity" : label.includes("regulon") ? "Regulon activity" : "Differential expression";
  return `<svg xmlns="http://www.w3.org/2000/svg" width="680" height="400" viewBox="0 0 680 400"><rect width="680" height="400" fill="#f8fafc"/><text x="38" y="38" font-family="sans-serif" font-size="20" fill="#172033">${title}</text><line x1="60" y1="340" x2="640" y2="340" stroke="#94a3b8"/><line x1="350" y1="70" x2="350" y2="340" stroke="#cbd5e1" stroke-dasharray="5 5"/><g fill="#276749" opacity=".8"><circle cx="170" cy="200" r="10"/><circle cx="230" cy="270" r="7"/><circle cx="495" cy="125" r="12"/><circle cx="540" cy="180" r="8"/></g><g fill="#64748b" opacity=".55"><circle cx="310" cy="290" r="6"/><circle cx="385" cy="300" r="6"/><circle cx="420" cy="255" r="7"/><circle cx="275" cy="245" r="5"/></g><text x="52" y="374" font-family="sans-serif" font-size="13" fill="#64748b">Effect size</text></svg>`;
}

test.beforeEach(async ({ page }) => {
  await installApiFixture(page);
});

test("analysis wizard is progressive and reviewable", async ({ page }) => {
  await page.goto("/analysis");
  await expect(page.getByRole("heading", { name: "Choose a dataset" })).toBeVisible();
  await page.screenshot({ path: path.join(screenshotDir, "analysis-chooser.png"), fullPage: true });

  await page.getByRole("button", { name: /Fly aging atlas/ }).click();
  await page.getByRole("button", { name: /^Differential Expression/ }).click();
  await page.getByLabel("Run name").fill("Exposure differential expression");
  await page.getByLabel("Variable of interest").selectOption("obs:condition");
  await page.getByLabel("Reference").selectOption("Control");
  await page.getByLabel("Compare with").selectOption("Exposed");
  await page.locator('select[name="covariateField"]').selectOption("obs:age");
  await page.getByRole("button", { name: "Add" }).click();
  await expect(page.locator(".chip-list").getByText("age · H5AD", { exact: false })).toBeVisible();
  await page.screenshot({ path: path.join(screenshotDir, "analysis-model-builder.png"), fullPage: true });

  await page.getByRole("button", { name: "Review analysis →" }).click();
  await expect(page.getByRole("heading", { name: "Review and run" })).toBeVisible();
  await expect(page.getByText("Design is ready")).toBeVisible();
});

test("run monitor and result dashboards render from immutable manifests", async ({ page }) => {
  await page.route("**/api/analysis/runs/run_deg", (route) => json(route, runFor("deg", "running")));
  await page.goto("/analysis/runs/run_deg");
  await expect(page.getByRole("heading", { name: runTitles.deg })).toBeVisible();
  await expect(page.getByText("Run progress")).toBeVisible();
  await page.screenshot({ path: path.join(screenshotDir, "analysis-run-monitor.png"), fullPage: true });

  await page.unroute("**/api/analysis/runs/run_deg");
  await installApiFixture(page);
  for (const type of Object.keys(runTitles) as RunType[]) {
    await page.goto(`/analysis/runs/run_${type}`);
    await expect(page.getByRole("heading", { name: runTitles[type] })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Results" })).toBeVisible();
    await expect(page.getByRole("table")).toBeVisible();
    await page.getByRole("button", { name: "Effect" }).click();
    await expect(page.getByRole("button", { name: "Effect ↑" })).toBeVisible();
    await page.screenshot({ path: path.join(screenshotDir, `analysis-results-${type}.png`), fullPage: true });
  }
});

test("analysis flow remains keyboard-usable on a narrow viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/analysis");
  const search = page.getByLabel("Search datasets");
  await search.focus();
  await expect(search).toBeFocused();
  await search.press("Tab");
  await expect(page.getByRole("button", { name: /Fly aging atlas/ })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Choose an analysis" })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
});
