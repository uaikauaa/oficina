import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const digest = bytes => `sha256:${createHash('sha256').update(bytes).digest('hex')}`;
const readJson = file => JSON.parse(readFileSync(file, 'utf8'));
const tarEntry = (archive, entry) => execFileSync('tar', ['-xOf', archive, entry], { maxBuffer: 128 * 1024 * 1024 });

export function verifyMigrationRebuild(producerFile, consumerFile, archive, expectedSha) {
  assert.match(expectedSha, /^[a-f0-9]{40}$/);
  const producer = readJson(producerFile);
  const consumer = readJson(consumerFile);
  assert.equal(producer.sourceSha, expectedSha);
  assert.equal(consumer.sourceSha, expectedSha);
  assert.equal(producer.sourceDateEpoch, consumer.sourceDateEpoch);
  assert.deepEqual(consumer.inputs, producer.inputs);
  assert.equal(producer.inputs.platform, 'linux/amd64');
  assert.equal(producer.reproduced, true);
  assert.equal(consumer.reproduced, false);
  assert.equal(producer.images.migrations.comparedDigests.length, 2);
  const expectedDigest = producer.images.migrations.digest;
  assert.match(expectedDigest, /^sha256:[a-f0-9]{64}$/);
  assert.ok(producer.images.migrations.comparedDigests.every(value => value === expectedDigest));
  assert.equal(consumer.images.migrations.digest, expectedDigest);
  const index = JSON.parse(tarEntry(archive, 'index.json'));
  assert.equal(index.manifests.length, 1);
  const descriptor = index.manifests[0];
  assert.deepEqual(descriptor.platform, { architecture: 'amd64', os: 'linux' });
  assert.equal(descriptor.digest, expectedDigest);
  const manifest = tarEntry(archive, `blobs/sha256/${expectedDigest.slice(7)}`);
  assert.equal(digest(manifest), expectedDigest);
  const image = JSON.parse(manifest);
  const configDigest = image.config.digest;
  assert.match(configDigest, /^sha256:[a-f0-9]{64}$/);
  const config = tarEntry(archive, `blobs/sha256/${configDigest.slice(7)}`);
  assert.equal(digest(config), configDigest);
  const configuration = JSON.parse(config);
  assert.equal(configuration.os, 'linux');
  assert.equal(configuration.architecture, 'amd64');
  assert.equal(configuration.config.Labels['org.opencontainers.image.revision'], expectedSha);
  assert.ok(image.layers.length > 0);
  assert.equal(configuration.rootfs.diff_ids.length, image.layers.length);
  for (const layer of image.layers) {
    assert.match(layer.digest, /^sha256:[a-f0-9]{64}$/);
    assert.equal(digest(tarEntry(archive, `blobs/sha256/${layer.digest.slice(7)}`)), layer.digest);
  }
  return { sourceSha: expectedSha, manifestDigest: expectedDigest, configDigest, layers: image.layers.length };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const [producer, consumer, archive, sha] = process.argv.slice(2);
  const result = verifyMigrationRebuild(producer, consumer, archive, sha);
  console.log(`PASS: migrations ${result.manifestDigest}, ${result.layers} camadas verificadas`);
}
