import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// Actionlint validates YAML syntax. This parser fails closed on the specific
// jobs, upload steps and full paths in this repository's workflow layout.
const expected = {
  'ci.yml': {
    'secret-history/Preservar resultado sem valores': ['${{ runner.temp }}/gitleaks-redacted.json'],
  },
  'validation.yml': {
    'image-audit/Preservar OCI exclusivamente cifrados para scanner confiavel': [
      '${{ runner.temp }}/transfer-manifest.json', '${{ runner.temp }}/backend.oci.tar.age',
      '${{ runner.temp }}/frontend.oci.tar.age', '${{ runner.temp }}/migrations.oci.tar.age',
    ],
    'image-audit/Preservar relatorio sanitizado do SHA': [
      '${{ runner.temp }}/image-audit-summary.json',
      '${{ runner.temp }}/release-images/release-manifest.json',
    ],
    'playwright/Guardar resumo de falha': ['${{ runner.temp }}/playwright-summary.json'],
  },
  'integration-real.yml': {
    'real-stack/Salvar resumo de falha': ['${{ runner.temp }}/real-integration-summary.json'],
  },
  'oracle-readiness.yml': {},
  'scout-trusted.yml': {
    'scout-audit/Guardar apenas relatorio sanitizado': ['${{ runner.temp }}/scout-report.json'],
    'scout-audit/Guardar diagnostico incompleto sanitizado': ['${{ runner.temp }}/scout-diagnostic.json'],
  },
};

function uploads(source) {
  const lines = source.split(/\r?\n/);
  let job;
  const found = {};
  let parsed = 0;
  for (let i = 0; i < lines.length; i++) {
    const jobMatch = lines[i].match(/^  ([\w-]+):\s*$/);
    if (jobMatch) { job = jobMatch[1]; continue; }
    if (!/^      - /.test(lines[i])) continue;
    const step = [lines[i]];
    while (i + 1 < lines.length && !/^      - |^  [\w-]+:|^[^\s#]/.test(lines[i + 1])) {
      step.push(lines[++i]);
    }
    const useLines = step.filter(value => /^        uses:/.test(value));
    assert.ok(useLines.length <= 1, 'Duplicate uses key');
    if (!useLines.length || !useLines[0].includes('upload-artifact')) continue;
    parsed++;
    assert.match(useLines[0], /^        uses: actions\/upload-artifact@[a-f0-9]{40}(?:\s+#.*)?$/);
    const name = step[0].match(/^      - name: (.+)$/)?.[1];
    assert.ok(name && job, 'Upload needs a job and named step');
    const withIndex = step.indexOf('        with:');
    assert.ok(withIndex >= 0, 'Upload needs with');
    const withLines = step.slice(withIndex + 1);
    const pathIndex = withLines.findIndex(value => /^          path:/.test(value));
    assert.ok(pathIndex >= 0, 'Upload needs path');
    const raw = withLines[pathIndex].slice('          path:'.length).trim();
    const paths = [];
    if (raw === '|') {
      for (const value of withLines.slice(pathIndex + 1)) {
        if (!value.startsWith('            ')) break;
        paths.push(value.trim());
      }
    } else paths.push(raw);
    assert.ok(paths.length && paths.every(Boolean), 'Upload path cannot be empty');
    const key = job + '/' + name;
    assert.ok(!Object.hasOwn(found, key), 'Duplicate upload step');
    found[key] = paths;
  }
  assert.equal(parsed, (source.match(/upload-artifact@/g) ?? []).length,
    'Upload not recognized by policy parser');
  return found;
}

function validate(workflow, source) {
  const actual = uploads(source);
  assert.deepEqual(Object.keys(actual).sort(), Object.keys(expected[workflow]).sort(),
    'Unexpected or missing upload step');
  for (const [step, paths] of Object.entries(actual)) {
    assert.deepEqual(paths, expected[workflow][step], 'Upload paths must match full allowlist');
    for (const path of paths) {
      const fixed = path.replaceAll('${{ runner.temp }}', '');
      assert.ok(!/[*?\[\]{}]/.test(fixed) && !path.endsWith('/'),
        'No directory, glob or unapproved expression');
    }
  }
}

function validateZipEntries(actual, allowed) {
  assert.deepEqual([...actual].sort(), [...allowed].sort(), 'Unexpected ZIP member');
  assert.equal(new Set(actual).size, actual.length, 'Duplicate ZIP member');
}

test('all five workflows use reviewed steps and full upload paths', () => {
  for (const workflow of Object.keys(expected)) {
    validate(workflow, readFileSync(new URL('../../.github/workflows/' + workflow, import.meta.url), 'utf8'));
  }
});

test('upload policy rejects bad paths, parser gaps and unreviewed actions', () => {
  const source = readFileSync(new URL('../../.github/workflows/validation.yml', import.meta.url), 'utf8');
  const good = '${{ runner.temp }}/playwright-summary.json';
  for (const bad of [
    '${{ runner.temp }}/other/playwright-summary.json', '${{ runner.temp }}/test-results/',
    '${{ runner.temp }}/*.json', '${{ secrets.X }}/playwright-summary.json',
    '${{ runner.temp }}/migrations-1.oci.tar', '${{ runner.temp }}/trace.zip',
    '${{ runner.temp }}/backend.log', '${{ runner.temp }}/trivy-secrets.json',
    '${{ runner.temp }}/credentials.txt',
  ]) assert.throws(() => validate('validation.yml', source.replace(good, bad)), bad);
  assert.throws(() => validate('validation.yml', source + '\n      - uses: actions/upload-artifact@' + 'a'.repeat(40)));
  assert.throws(() => validate('validation.yml', source.replace(
    '        uses: actions/upload-artifact@', '          uses: actions/upload-artifact@')));
});

test('ZIP inventory policy rejects unexpected and duplicate members', () => {
  const allowed = ['transfer-manifest.json', 'backend.oci.tar.age',
    'frontend.oci.tar.age', 'migrations.oci.tar.age'];
  validateZipEntries(allowed, allowed);
  for (const extra of ['migrations-1.oci.tar', 'trace.zip', 'backend.log',
    'trivy-secrets.json', 'credentials.txt']) {
    assert.throws(() => validateZipEntries([...allowed, extra], allowed));
  }
  assert.throws(() => validateZipEntries([...allowed, allowed[0]], allowed));
});

test('incomplete Scout diagnostics have a separate exact-file upload allowlist', () => {
  const source = readFileSync(new URL('../../.github/workflows/scout-trusted.yml', import.meta.url), 'utf8');
  const diagnostic = '${{ runner.temp }}/scout-diagnostic.json';
  validate('scout-trusted.yml', source);
  for (const forbidden of ['${{ runner.temp }}/scout-input/', '${{ runner.temp }}/*.json',
    '${{ runner.temp }}/scout-input/scout-backend.sarif.json',
    '${{ runner.temp }}/scout-input/scout-backend.sbom.json',
    '${{ runner.temp }}/backend.oci.tar', '${{ runner.temp }}/scout-age-identity']) {
    assert.throws(() => validate('scout-trusted.yml', source.replace(diagnostic, forbidden)));
  }
  assert.doesNotMatch(source, /continue-on-error:/);
});

test('age producer reads only the versioned recipient and pins its hash before encryption', () => {
  const producer = readFileSync(new URL('../../.github/workflows/validation.yml', import.meta.url), 'utf8');
  const intake = readFileSync(new URL('./scout-intake.py', import.meta.url), 'utf8');
  const expectedFingerprint = intake.match(/"G20261223": "([a-f0-9]{64})"/)?.[1];
  assert.ok(expectedFingerprint);
  assert.deepEqual(producer.match(/\bvars\.SCOUT_AGE_RECIPIENT\w*/g), ['vars.SCOUT_AGE_RECIPIENT_G20261223']);
  const pinCheck = producer.indexOf(`[[ "$SCOUT_AGE_RECIPIENT_SHA256" == '${expectedFingerprint}' ]]`);
  const encryption = producer.indexOf('age/age" -r "$SCOUT_AGE_RECIPIENT"');
  assert.ok(pinCheck >= 0 && encryption > pinCheck);
  assert.ok(producer.includes("ageGeneration: 'G20261223', ageRecipientSha256: process.env.SCOUT_AGE_RECIPIENT_SHA256"));
  assert.doesNotMatch(producer, /secrets\.SCOUT_AGE_IDENTITY/);
});

test('only the validated intake output selects the corresponding protected age secret', () => {
  const trusted = readFileSync(new URL('../../.github/workflows/scout-trusted.yml', import.meta.url), 'utf8');
  assert.match(trusted, /^    environment: security-audit$/m);
  assert.match(trusted, /^    if: github\.event_name == 'workflow_dispatch' && github\.repository == 'uaikauaa\/oficina' && github\.ref == 'refs\/heads\/main' && github\.actor == 'uaikauaa' && github\.triggering_actor == 'uaikauaa'$/m);
  const decryptSteps = trusted.split(/^      - name: /m).filter(step => step.includes('secrets.SCOUT_AGE_IDENTITY'));
  assert.equal(decryptSteps.length, 2);
  for (const [step, generation, secret] of [
    [decryptSteps[0], 'LEGACY', 'SCOUT_AGE_IDENTITY'],
    [decryptSteps[1], 'G20261223', 'SCOUT_AGE_IDENTITY_G20261223'],
  ]) {
    assert.ok(step.includes(`if: steps.scout-intake.outputs.age_generation == '${generation}'`));
    assert.deepEqual(step.match(/\bsecrets\.SCOUT_AGE_IDENTITY\w*/g), [`secrets.${secret}`]);
  }
  const versioned = decryptSteps[1];
  const fingerprintCheck = versioned.indexOf('== "$SCOUT_AGE_RECIPIENT_SHA256"');
  assert.ok(fingerprintCheck >= 0 && versioned.indexOf('age/age" -d') > fingerprintCheck);
  assert.match(trusted, /id: scout-intake[\s\S]+run: python3 scripts\/ci\/scout-intake\.py download/);
});
