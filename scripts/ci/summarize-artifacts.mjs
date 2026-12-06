import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import path from 'node:path';

const [kind, output] = process.argv.slice(2);
if (!['image-audit', 'playwright', 'real-integration'].includes(kind) || !output) {
  throw new Error('Unknown sanitized artifact kind');
}
const root = process.env.RUNNER_TEMP;
if (!root) throw new Error('RUNNER_TEMP is required');
const summary = {
  kind,
  repository: process.env.GITHUB_REPOSITORY,
  sourceSha: process.env.SOURCE_SHA,
  runId: Number(process.env.GITHUB_RUN_ID),
  runAttempt: Number(process.env.GITHUB_RUN_ATTEMPT),
  jobStatus: process.env.JOB_STATUS,
};
if (kind === 'image-audit') {
  const file = path.join(root, 'release-images/release-manifest.json');
  if (existsSync(file)) {
    const release = JSON.parse(readFileSync(file, 'utf8'));
    if (release.sourceSha !== summary.sourceSha) throw new Error('Release SHA mismatch');
    summary.platform = release.inputs.platform;
    summary.reproduced = release.reproduced;
    summary.images = Object.fromEntries(['backend', 'frontend', 'migrations']
      .filter(service => release.images[service])
      .map(service => [service, { manifestDigest: release.images[service].digest }]));
  }
  for (const service of ['backend', 'frontend', 'migrations']) {
    const file = path.join(root, `sbom-${service}.json`);
    if (existsSync(file)) {
      const sbom = JSON.parse(readFileSync(file, 'utf8'));
      summary[`sbomComponents${service}`] = sbom.components?.length ?? 0;
    }
  }
}
writeFileSync(output, JSON.stringify(summary, null, 2) + '\n', { mode: 0o600 });
