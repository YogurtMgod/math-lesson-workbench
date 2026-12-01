export function sendUpload(url, file, token, onProgress, makeRequest = () => new XMLHttpRequest()) {
  return new Promise((resolve, reject) => {
    const xhr = makeRequest();
    let timer, settled = false;
    const finish = (error, data) => {
      if (settled) return;
      settled = true; clearTimeout(timer);
      if (error) reject(error); else resolve(data);
    };
    const arm = milliseconds => {
      if (settled) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        finish(new Error('上传或转换等待超时，请先查看上传记录，确认是否已入库再重试'));
        xhr.abort();
      }, milliseconds);
    };
    xhr.open('POST', url);
    xhr.setRequestHeader('X-Beike-Token', token);
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.upload.onprogress = event => {
      if (settled) return;
      arm(event.lengthComputable && event.loaded === event.total ? 300000 : 120000);
      if (event.lengthComputable) onProgress(Math.round(event.loaded / event.total * 100));
    };
    xhr.upload.onload = () => arm(300000); // Allow Word's bounded conversion to finish.
    xhr.onload = () => {
      try {
        const data = JSON.parse(xhr.responseText);
        if (xhr.status !== 200) throw new Error(data.error || '导入失败');
        if (!data.id) throw new Error('未收到资料编号，请先查看上传记录再重试');
        finish(null, data);
      } catch (error) { finish(error); }
    };
    xhr.onerror = () => finish(new Error('上传失败，请检查本地服务及上传记录后重试'));
    xhr.onabort = () => finish(new Error('上传已中断，请先查看上传记录再重试'));
    xhr.ontimeout = () => finish(new Error('上传等待超时，请先查看上传记录再重试'));
    arm(120000);
    try { xhr.send(file); } catch (error) { finish(error); }
  });
}
