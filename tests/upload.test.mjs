import test from 'node:test';
import assert from 'node:assert/strict';
import { sendUpload } from '../frontend/src/upload.mjs';

function request() {
  return { upload: {}, open() {}, setRequestHeader() {}, send() {},
    abort() { this.aborted = true; this.onabort(); } };
}

test('stalled upload rejects, aborts, and permits the next request', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const xhr = request();
  const pending = sendUpload('/api/upload', {}, 'test', () => {}, () => xhr);
  const rejected = assert.rejects(pending, /等待超时/);
  t.mock.timers.tick(120000);
  await rejected;
  assert.equal(xhr.aborted, true);
  const next = request();
  const success = sendUpload('/api/upload', {}, 'test', () => {}, () => next);
  next.status = 200; next.responseText = '{"id":"saved","job_id":"queued"}'; next.onload();
  assert.equal((await success).job_id, 'queued');
});

test('upload progress resets idle time and conversion has its own deadline', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const xhr = request(), progress = [];
  const pending = sendUpload('/api/upload', {}, 'test', value => progress.push(value), () => xhr);
  const rejected = assert.rejects(pending, /等待超时/);
  t.mock.timers.tick(110000);
  xhr.upload.onprogress({ lengthComputable: true, loaded: 50, total: 100 });
  t.mock.timers.tick(110000);
  assert.equal(xhr.aborted, undefined);
  xhr.upload.onload();
  t.mock.timers.tick(299999);
  assert.equal(xhr.aborted, undefined);
  t.mock.timers.tick(1);
  await rejected;
  assert.deepEqual(progress, [50]);
});

test('successful response clears deadlines', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const xhr = request();
  const pending = sendUpload('/api/upload', {}, 'test', () => {}, () => xhr);
  xhr.status = 200; xhr.responseText = '{"id":"saved"}'; xhr.onload();
  assert.equal((await pending).id, 'saved');
  t.mock.timers.tick(300000);
  assert.equal(xhr.aborted, undefined);
});

test('malformed, rejected, and disconnected responses release the upload', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  for (const [status, body, pattern] of [[400, '{"error":"文件不合法"}', /文件不合法/],
      [200, '{}', /资料编号/], [200, '<html>', /JSON/]]) {
    const xhr = request();
    const pending = sendUpload('/api/upload', {}, 'test', () => {}, () => xhr);
    const rejected = assert.rejects(pending, pattern);
    xhr.status = status; xhr.responseText = body; xhr.onload();
    await rejected;
  }
  const xhr = request();
  const pending = sendUpload('/api/upload', {}, 'test', () => {}, () => xhr);
  const rejected = assert.rejects(pending, /上传失败/);
  xhr.onerror(); await rejected;
});
