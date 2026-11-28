const nativeFetch=window.fetch.bind(window);
window.fetch=async(...args)=>{
  const response=await nativeFetch(...args);
  const url=String(args[0]);
  const path=new URL(url,location.href).pathname;
  if(response.ok&&/^\/api\/tasks\/[0-9a-f]{32}\/view$/.test(path)){
    response.clone().json().then(view=>{
      const banner=document.getElementById('taskWarnings');
      if(!banner)return;
      const metadata=document.getElementById('taskConfig');
      if(metadata)metadata.textContent=`术语库 ${view.vocabularyVersion||'未知'} · schema ${view.terminologySchemaVersion||view.terminologyVersion||'未知'} · ${view.terminologyPath||'路径未知'} · SHA-256 ${view.terminologyDigest||'未知'}`;
      const download=document.getElementById('diagnosticDownload');
      if(download)download.href=`/api/tasks/${view.taskId}/diagnostics`;
      const warnings=[...(view.warnings||[])];
      for(const file of view.sources||[]){
        if(file.status==='done'&&!(file.catalog||[]).length&&file.analysisWarning)warnings.push(`${file.name}：${file.analysisWarning}`);
      }
      banner.hidden=warnings.length===0;
      banner.textContent=warnings.join('；');
    }).catch(()=>{});
  }
  return response;
};
