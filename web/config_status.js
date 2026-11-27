const nativeFetch=window.fetch.bind(window);
window.fetch=async(...args)=>{
  const response=await nativeFetch(...args);
  const url=String(args[0]);
  if(response.ok&&/^\/api\/tasks\/[0-9a-f]{32}$/.test(new URL(url,location.href).pathname)){
    response.clone().json().then(task=>{
      const banner=document.getElementById('taskWarnings');
      if(!banner)return;
      const metadata=document.getElementById('taskConfig');
      if(metadata)metadata.textContent=`术语库 ${task.vocabulary_version??'未知'} · schema ${task.terminology_schema_version??task.terminology_version??'未知'} · ${task.terminology_path??'路径未知'} · SHA-256 ${task.terminology_digest??'未知'}`;
      const download=document.getElementById('diagnosticDownload');
      if(download)download.href=`/api/tasks/${task.id}/diagnostics`;
      const warnings=[...(task.warnings||[])];
      for(const file of task.files||[]){
        if(file.status==='done'&&!(file.results||[]).length&&file.analysis_warning)warnings.push(`${file.name}：${file.analysis_warning}`);
      }
      banner.hidden=warnings.length===0;
      banner.textContent=warnings.join('；');
    }).catch(()=>{});
  }
  return response;
};
