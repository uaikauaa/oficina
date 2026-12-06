import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { verifyMigrationRebuild } from './verify-migrations-rebuild.mjs';

const sha = 'a'.repeat(40);
const hash = bytes => `sha256:${createHash('sha256').update(bytes).digest('hex')}`;

function fixture(change = {}) {
  const root = mkdtempSync(path.join(tmpdir(), 'oci-identity-test-'));
  const layout = path.join(root, 'layout');
  mkdirSync(path.join(layout, 'blobs/sha256'), { recursive: true });
  const blob = bytes => {
    const value = hash(bytes);
    writeFileSync(path.join(layout, 'blobs/sha256', value.slice(7)), bytes);
    return value;
  };
  const layer = Buffer.from('synthetic layer');
  const layerDigest = blob(layer);
  const configDigest = blob(Buffer.from(JSON.stringify({ os: 'linux', architecture: 'amd64',
    config: { Labels: { 'org.opencontainers.image.revision': sha } }, rootfs: { diff_ids: [layerDigest] } })));
  const manifestDigest = blob(Buffer.from(JSON.stringify({ config: { digest: configDigest },
    layers: [{ digest: layerDigest }] })));
  writeFileSync(path.join(layout, 'index.json'), JSON.stringify({ manifests: [{ digest: manifestDigest,
    platform: { os: 'linux', architecture: 'amd64' } }] }));
  writeFileSync(path.join(layout, 'oci-layout'), JSON.stringify({ imageLayoutVersion: '1.0.0' }));
  const archive = path.join(root, 'image.tar');
  execFileSync('tar', ['-cf', archive, '-C', layout, 'index.json', 'oci-layout', 'blobs']);
  const inputs = { platform: 'linux/amd64', buildkit: 'pinned@sha256:' + 'b'.repeat(64) };
  const producer = { sourceSha: sha, sourceDateEpoch: 1, inputs, reproduced: true,
    images: { migrations: { digest: manifestDigest, comparedDigests: [manifestDigest, manifestDigest] } } };
  const consumer = { ...producer, reproduced: false,
    images: { migrations: { digest: manifestDigest, comparedDigests: [manifestDigest] } } };
  Object.assign(producer, change.producer);
  Object.assign(consumer, change.consumer);
  const producerFile = path.join(root, 'producer.json');
  const consumerFile = path.join(root, 'consumer.json');
  writeFileSync(producerFile, JSON.stringify(producer));
  writeFileSync(consumerFile, JSON.stringify(consumer));
  return { root, layout, archive, producerFile, consumerFile, manifestDigest, configDigest, layerDigest };
}

function run(change, mutate) {
  const f = fixture(change);
  try {
    mutate?.(f);
    return verifyMigrationRebuild(f.producerFile, f.consumerFile, f.archive, sha);
  } finally {
    rmSync(f.root, { recursive: true, force: true });
  }
}

test('producer and independent consumer match exactly', () => {
  assert.equal(run({}).sourceSha, sha);
});
test('different digest stops before image execution', () => {
  assert.throws(() => run({ consumer: { images: { migrations: { digest: 'sha256:' + '0'.repeat(64) } } } }));
});
test('wrong SHA stops before image execution', () => {
  assert.throws(() => run({ producer: { sourceSha: '0'.repeat(40) } }));
});
test('wrong platform stops before image execution', () => {
  assert.throws(() => run({ consumer: { inputs: { platform: 'linux/arm64' } } }));
});
test('tampered manifest stops before image execution', () => {
  assert.throws(() => run({}, f => {
    writeFileSync(path.join(f.layout, 'blobs/sha256', f.manifestDigest.slice(7)), '{}');
    execFileSync('tar', ['-cf', f.archive, '-C', f.layout, 'index.json', 'oci-layout', 'blobs']);
  }));
});
test('tampered configuration and layer stop before image execution', () => {
  for (const digest of ['configDigest', 'layerDigest']) {
    assert.throws(() => run({}, f => {
      writeFileSync(path.join(f.layout, 'blobs/sha256', f[digest].slice(7)), 'tampered');
      execFileSync('tar', ['-cf', f.archive, '-C', f.layout, 'index.json', 'oci-layout', 'blobs']);
    }));
  }
});
