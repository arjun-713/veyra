import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {after,before,describe,test} from 'node:test';
import {fileURLToPath} from 'node:url';
import {createServer,type ViteDevServer} from 'vite';
import {acceptBenchmarkReport, percent, qualityResourceRows, semanticQuality, storageComparison, timesSmaller} from '../src/renderer/benchmark-report.ts';

const generic = JSON.parse(readFileSync(new URL('./fixtures/benchmark-v2-generic.json', import.meta.url), 'utf8'));
const semanticposs = JSON.parse(readFileSync(new URL('../../../reports/external-review/benchmark_run.json', import.meta.url), 'utf8'));
const clone = (value: unknown) => JSON.parse(JSON.stringify(value));

describe('benchmark report', () => {
  test('canonical generated reports render every public policy from the producer table', () => {
    const accepted = acceptBenchmarkReport(generic, 'generated');
    assert.equal(accepted.complete, true);
    assert.deepEqual(accepted.issues, []);
    const rows = qualityResourceRows(accepted.report);
    assert.deepEqual(rows.map(row => row.policy), ['uniform5', 'uniform40', 'distance_lod', 'utility_lod']);
    for (const row of rows) {
      const producer = generic.quality_resource.policies.find((item: any) => item.policy === row.policy);
      assert.equal(row.source, 'quality_resource');
      assert.equal(row.logicalBytes, producer.logical_map_bytes);
      assert.equal(row.mapP50Ms, producer.map_update_p50_ms);
      assert.equal(row.heightAccuracy10, producer.height_accuracy_10cm);
      assert.equal(row.completion, producer.completion_fraction);
      assert.equal(row.p95Reliable, false, 'four samples cannot support a p95 claim');
    }
  });

  test('semantic mIoU reads semantic_quality.overall.miou as a fraction and flags ground truth', () => {
    const semantic = semanticQuality(acceptBenchmarkReport(semanticposs, 'loaded').report);
    assert.equal(semantic.status, 'measured');
    assert.equal(semantic.miou, semanticposs.semantic_quality.overall.miou);
    assert.equal(percent(semantic.miou), '100%');
    assert.equal(semantic.bins.length, 4);
    assert.deepEqual([semantic.bins[0].minM, semantic.bins[0].maxM], [0, 10]);
    assert.equal(semantic.groundTruth, true);
    const model = clone(semanticposs);
    model.perception.status.semantic = 'cenet';
    model.semantic_quality.overall.miou = 0.4321;
    const neural = semanticQuality(model);
    assert.equal(neural.groundTruth, false);
    assert.equal(percent(neural.miou), '43.2%');
  });

  test('unlabelled points are left out when the report separates them', () => {
    const report = clone(semanticposs);
    report.semantic_quality.overall.labelled = {points: 10, accuracy: 0.9, miou: 0.5};
    const {accuracy, miou, points} = semanticQuality(report);
    assert.deepEqual({accuracy, miou, points}, {accuracy: 0.9, miou: 0.5, points: 10});
  });

  test('missing or invalid quality stays unavailable, never zero', () => {
    const semantic = semanticQuality(generic);
    assert.equal(semantic.status, 'unavailable');
    assert.equal(semantic.miou, null);
    assert.match(semantic.reason!, /paired adapter labels/);
    const broken = clone(semanticposs);
    broken.semantic_quality.overall.miou = 1.7;
    assert.equal(semanticQuality(broken).miou, null);
    const partial = clone(generic);
    partial.quality_resource.policies[1] = {policy: 'uniform40', status: 'measured', logical_map_bytes: null, completion_fraction: 'n/a', map_update_p50_ms: 0};
    const row = qualityResourceRows(partial).find(item => item.policy === 'uniform40')!;
    assert.equal(row.logicalBytes, null);
    assert.equal(row.completion, null);
    assert.equal(row.mapP50Ms, 0, 'a measured zero stays zero');
    assert.equal(percent(null), '—');
  });

  test('summary-only and provenance-free reports are accepted but marked incomplete', () => {
    // Shape of the lossy benchmark event the runtime used to send.
    const summary = {schema_version: 2, dataset: 'generic', sequence: 's', policies: Object.fromEntries(
      Object.entries(generic.policies).map(([name, policy]: [string, any]) => [name, {aggregate: policy.aggregate, quality: policy.runs.at(-1).quality}]))};
    const accepted = acceptBenchmarkReport(summary, 'generated');
    assert.equal(accepted.complete, false);
    assert.ok(accepted.issues.some(issue => issue.includes('Provenance is missing')));
    assert.ok(accepted.issues.some(issue => issue.includes('No raw repetitions')));
    const rows = qualityResourceRows(accepted.report);
    assert.ok(rows.every(row => row.source === 'derived'));
    assert.equal(rows[0].mapP50Ms, generic.policies.uniform5.aggregate.stage_latency_ns.map_update.p50 / 1e6);
  });

  test('legacy desktop exports are migrated narrowly; malformed input is rejected', () => {
    const legacy = {mapping: {schema_version: 2, policies: generic.policies}, provenance: generic.provenance};
    const accepted = acceptBenchmarkReport(legacy, 'loaded');
    assert.equal(accepted.migratedFrom, 'mapping-wrapper');
    assert.equal(accepted.report.provenance.git_sha, generic.provenance.git_sha);
    assert.equal(qualityResourceRows(accepted.report)[0].source, 'derived');
    assert.throws(() => acceptBenchmarkReport(null, 'loaded'), /JSON object/);
    assert.throws(() => acceptBenchmarkReport([], 'loaded'), /JSON object/);
    assert.throws(() => acceptBenchmarkReport({schema_version: 1, policies: {}}, 'loaded'), /schema 1/);
    assert.throws(() => acceptBenchmarkReport({schema_version: 3, policies: {}}, 'loaded'), /schema 3/);
    assert.throws(() => acceptBenchmarkReport({policies: {}}, 'loaded'), /schema null/);
    assert.throws(() => acceptBenchmarkReport({schema_version: 2}, 'loaded'), /no policies/);
  });

  test('export keeps the complete accepted report, and live and loaded views agree', () => {
    const live = acceptBenchmarkReport(clone(generic), 'generated');
    const exported = JSON.parse(JSON.stringify(live.report));
    const reopened = acceptBenchmarkReport(exported, 'loaded');
    assert.deepEqual(exported, generic);
    assert.deepEqual(qualityResourceRows(reopened.report), qualityResourceRows(live.report));
  });

  function withStorage(report: any) {
    const copy = clone(report);
    const logical = (policy: string) => copy.policies[policy].runs.at(-1).metrics.memory.logical_map_bytes;
    copy.reference_baselines.sparse_5cm_3d = {status: 'measured', comparison_basis: 'final_window', final_window: {occupied_voxels: 1000, logical_bytes: 16000, accounted_allocated_bytes: 32000}, cumulative: {occupied_voxels: 1200, logical_bytes: 19200, accounted_allocated_bytes: 38400}};
    copy.reference_baselines.dense_5cm_3d_window = {status: 'analytical_only', window_radius_m: 100.001, dense_voxel_count: 1e9, estimated_dense_bytes: 16e9};
    copy.storage_comparison = {
      schema_version: 1,
      sparse_3d: {evidence: 'measured', occupied_voxels: 1000, logical_bytes: 16000, accounted_allocated_bytes: 32000},
      dense_3d: {evidence: 'analytical', dense_voxel_count: 1e9, estimated_dense_bytes: 16e9},
      policies: Object.fromEntries(['uniform5', 'uniform40', 'distance_lod', 'utility_lod'].map(policy => [policy, {logical_map_bytes: logical(policy), allocated_map_bytes: logical(policy) * 2, active_cells: 10}])),
    };
    return copy;
  }

  test('storage comparison lists dense 3D, sparse 3D and four 2.5D policies with evidence and ratios', () => {
    const report = withStorage(generic);
    const rows = storageComparison(report);
    assert.deepEqual(rows.map(row => row.key), ['dense_3d', 'sparse_3d', 'uniform5', 'uniform40', 'distance_lod', 'utility_lod']);
    assert.deepEqual(rows.map(row => row.kind), ['analytical', 'measured', 'measured', 'measured', 'measured', 'measured']);
    const dense = rows[0], sparse = rows[1], u5 = rows[2];
    assert.equal(dense.bytes, 16e9);
    assert.equal(dense.cells, 1e9);
    assert.match(dense.detail, /100 m map window/);
    assert.equal(sparse.bytes, 16000);
    assert.equal(sparse.allocatedBytes, 32000);
    assert.equal(sparse.timesSmallerThanDense, 1e6);
    const logical = generic.policies.uniform5.runs.at(-1).metrics.memory.logical_map_bytes;
    assert.equal(u5.bytes, logical);
    assert.equal(u5.allocatedBytes, logical * 2);
    assert.equal(u5.timesSmallerThanSparse, 16000 / logical);
    assert.equal(u5.timesSmallerThanDense, 16e9 / logical);
  });

  test('storage values that are missing are unavailable, never zero', () => {
    const report = withStorage(generic);
    report.storage_comparison.sparse_3d.logical_bytes = null;
    report.storage_comparison.dense_3d.estimated_dense_bytes = null;
    report.storage_comparison.policies.uniform40.logical_map_bytes = null;
    delete report.storage_comparison.policies.utility_lod;
    const rows = storageComparison(report);
    const byKey = Object.fromEntries(rows.map(row => [row.key, row]));
    assert.equal(byKey.dense_3d.kind, 'unavailable');
    assert.equal(byKey.dense_3d.bytes, null, 'no fallback to the stream-bounds estimate when the block exists');
    assert.equal(byKey.sparse_3d.kind, 'unavailable');
    assert.equal(byKey.uniform40.kind, 'unavailable');
    assert.equal(byKey.uniform40.bytes, null);
    // A policy absent from the block falls back to its measured quality/resource row.
    assert.equal(byKey.utility_lod.kind, 'measured');
    assert.equal(byKey.utility_lod.bytes, generic.policies.utility_lod.runs.at(-1).metrics.memory.logical_map_bytes);
    assert.equal(byKey.uniform5.timesSmallerThanSparse, null);
    assert.equal(timesSmaller(null), 'unavailable');
    assert.equal(timesSmaller(12.34), '12.3× smaller');
    assert.equal(timesSmaller(0.5), '2× larger');
    assert.equal(timesSmaller(123456), `${(123456).toLocaleString()}× smaller`);
  });

  test('reports without storage_comparison fall back to the analytical stream-bounds grid', () => {
    const rows = storageComparison(semanticposs);
    assert.equal(rows[0].kind, 'analytical');
    assert.equal(rows[0].bytes, semanticposs.reference_baselines.uniform_5cm_3d.estimated_dense_bytes);
    assert.match(rows[0].detail, /stream XYZ bounds/);
    assert.equal(rows[1].kind, 'unavailable');
    assert.equal(rows[1].bytes, null);
    for (const row of rows.slice(2)) {
      assert.equal(row.kind, 'measured', row.key);
      assert.ok(row.timesSmallerThanDense! > 1, row.key);
      assert.equal(row.timesSmallerThanSparse, null, row.key);
    }
    const empty = storageComparison({schema_version: 2, policies: {}});
    assert.ok(empty.every(row => row.kind === 'unavailable' && row.bytes === null));
  });
});

// Renders the real Results screen from real producer reports.
describe('results screen', () => {
  const root = fileURLToPath(new URL('..', import.meta.url));
  let server: ViteDevServer;
  let html: (report: unknown, options?: Record<string, unknown>) => string;
  before(async () => {
    server = await createServer({configFile: `${root}vite.renderer.config.ts`, root, server: {middlewareMode: true, hmr: false}, appType: 'custom', logLevel: 'error'});
    const {render} = await server.ssrLoadModule('svelte/server');
    const {default: Results} = await server.ssrLoadModule('/src/renderer/Results.svelte');
    html = (report, options = {}) => render(Results, {props: {session: {
      stage: 'ready', plan: {count: 60}, built: {choice: {scene: '00', neural: true, policy: 'distance_lod'}},
      measurement: {state: report ? 'done' : 'idle', progress: null, report}, ...options,
    }}}).body.replace(/<!--[^>]*-->/g, '');
  });
  after(async () => { await server?.close(); });

  test('shows memory, speed and all four settings without invented values', () => {
    for (const report of [semanticposs, generic]) {
      const body = html(report);
      assert.match(body, /Memory/);
      for (const name of ['Finer near the vehicle', '5 cm everywhere', '40 cm everywhere']) assert.ok(body.includes(name), name);
      assert.doesNotMatch(body, /NaN|undefined|Infinity/);
    }
  });
  test('a full grid is called calculated, never measured', () => {
    assert.match(html(semanticposs), /calculated, never built/);
  });
  test('labels supplied by the recording never count as recognition', () => {
    const body = html(semanticposs);
    assert.match(body, /Nothing to measure/);
    assert.doesNotMatch(body, /Points labelled correctly/);
    const neural = clone(semanticposs);
    neural.perception.status.semantic = 'waffleiron';
    assert.match(html(neural), /Points labelled correctly/);
  });
  test('says plainly when this computer is too slow for the sensor', () => {
    const slow = clone(semanticposs);
    slow.shared_stage_latency_ns.perception.p50 = 2.2e9;
    assert.match(html(slow), /Too slow to run live/);
    slow.shared_stage_latency_ns.perception.p50 = 1e6;
    slow.quality_resource.policies.find((row: any) => row.policy === 'distance_lod').map_update_p50_ms = 5;
    assert.match(html(slow), /Keeps up/);
  });
  test('objects kept appear only in reports that measured them', () => {
    const report = clone(semanticposs), rows = report.quality_resource.policies;
    for (const row of rows) row.vehicle_retention_fraction = row.pedestrian_retention_fraction = null;
    assert.doesNotMatch(html(report), /Vehicles kept/);
    rows[2].vehicle_retention_fraction = .97;
    assert.match(html(report), /Vehicles kept/);
  });
  test('before a measurement it offers one, once the map exists', () => {
    assert.match(html(null), /Measure this scene/);
    assert.match(html(null, {stage: 'building'}), /Available once the map is built/);
  });
});
