import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const allowed = new Set([
  'gitleaks-redacted.json',
  'transfer-manifest.json',
  'backend.oci.tar.age',
  'frontend.oci.tar.age',
  'migrations.oci.tar.age',
  'image-audit-summary.json',
  'release-manifest.json',
  'playwright-summary.json',
  'real-integration-summary.json',
  'scout-report.json',
]);

function uploadedPaths(source) {
  const paths = [];
  const lines = source.split(/\r?\n/);
  for (let index = 0; index < lines.length; index++) {
    if (!lines[index].includes('actions/upload-artifact@')) continue;
    const block = lines.slice(index + 1).join('\n').match(/\n\s+path: (?:\|\n((?:\s{12}[^\n]+\n?)+)|([^\n]+))/);
    assert.ok(block, 'Every upload requires explicit paths');
    paths.push(...(block[1] ?? block[2]).trim().split(/\r?\n/).map(value => value.trim()));
  }
  return paths;
}

function validate(paths) {
  assert.ok(paths.length > 0);
  for (const path of paths) {
    assert.ok(!path.endsWith('/') && !path.includes('*'), 'Directories and globs are forbidden');
    const name = path.split('/').at(-1);
    assert.ok(allowed.has(name), `Upload forbidden: ${name}`);
  }
}

test('all five workflows upload only reviewed filenames', () => {
  for (const name of ['ci', 'validation', 'integration-real', 'oracle-readiness', 'scout-trusted']) {
    const source = readFileSync(new URL(`../../.github/workflows/${name}.yml`, import.meta.url), 'utf8');
    const paths = uploadedPaths(source);
    if (name !== 'oracle-readiness') validate(paths);
    else assert.equal(paths.length, 0);
  }
});

test('raw images, traces, logs, directories and unexpected reports are rejected', () => {
  for (const forbidden of ['migrations-1.oci.tar', 'trace.zip', 'backend.log', 'test-results/',
    'playwright-report/', 'trivy-backend-secrets.json', 'secret.txt']) {
    assert.throws(() => validate([forbidden]));
  }
});
