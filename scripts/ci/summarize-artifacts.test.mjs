import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

test('summary never copies raw scanner findings, paths or synthetic credentials', () => {
  const root = mkdtempSync(path.join(tmpdir(), 'oficina-summary-test-'));
  try {
    mkdirSync(path.join(root, 'release-images'));
    writeFileSync(path.join(root, 'release-images/release-manifest.json'), JSON.stringify({
      sourceSha: 'a'.repeat(40), inputs: { platform: 'linux/amd64' }, reproduced: true,
      images: { migrations: { digest: 'sha256:' + 'b'.repeat(64) } },
      privateField: 'SYNTHETIC-SECRET-MUST-NOT-LEAK',
    }));
    writeFileSync(path.join(root, 'sbom-migrations.json'), JSON.stringify({
      components: [{ name: 'PRIVATE-COMPONENT', path: '/private/path' }],
    }));
    writeFileSync(path.join(root, 'trivy-migrations-secrets.json'),
      JSON.stringify({ Results: [{ Secret: 'SYNTHETIC-SECRET-MUST-NOT-LEAK' }] }));
    const output = path.join(root, 'summary.json');
    execFileSync(process.execPath, [fileURLToPath(new URL('./summarize-artifacts.mjs', import.meta.url)),
      'image-audit', output], { env: { ...process.env, RUNNER_TEMP: root,
      SOURCE_SHA: 'a'.repeat(40), GITHUB_RUN_ID: '1', GITHUB_RUN_ATTEMPT: '1' } });
    const content = readFileSync(output, 'utf8');
    assert.doesNotMatch(content, /PRIVATE-COMPONENT|SYNTHETIC-SECRET|private\/path/);
    assert.equal(JSON.parse(content).sbomComponentsmigrations, 1);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
