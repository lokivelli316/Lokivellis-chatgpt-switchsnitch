const $ = s => document.querySelector(s);

function render(el,text,ok=true){
  el.textContent=text;
  el.style.color=ok?'var(--g)':'var(--bad)';
}

function mark(name){
  $('#lamp').classList.add('on');
  $('#clickState').textContent=name+' pressed @ '+new Date().toLocaleTimeString();
  clearTimeout(mark.t);
  mark.t=setTimeout(()=>$('#lamp').classList.remove('on'),900);
}

async function api(path,body={},target=$('#actionOut')){
  render(target,'REQUESTING '+path+' ...',true);
  try{
    const r=await fetch(path,{
      method:'POST',
      cache:'no-store',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)
    });
    const j=await r.json();
    render(target,(j.ok?'OK\n':'HOLD\n')+(j.output||j.error||'(no output)'),!!j.ok);
    return j;
  }catch(e){
    render(target,'FETCH ERROR\n'+String(e),false);
    return null;
  }
}

async function pairDevice(){
  mark('PAIR DEVICE');
  const b=$('#btnPair'), old=b.textContent;
  b.disabled=true; b.textContent='PAIRING...';
  try{
    const j=await api('/api/pair',{
      host:$('#pairHost').value.trim(),
      port:$('#pairPort').value.trim(),
      code:$('#pairCode').value.trim()
    });
    $('#pairCode').value='';
    if(j&&j.ok) await refreshDevices();
  }finally{
    b.disabled=false; b.textContent=old;
  }
}

async function connectDevice(){
  mark('CONNECT');
  const j=await api('/api/connect',{
    host:$('#connectHost').value.trim(),
    port:$('#connectPort').value.trim()
  });
  if(j&&j.ok) await refreshDevices();
}

function refreshDevices(){
  mark('REFRESH DEVICES');
  return api('/api/status',{},$('#deviceOut'));
}

async function disconnectDevice(){
  mark('DISCONNECT');
  const j=await api('/api/disconnect',{
    host:$('#connectHost').value.trim(),
    port:$('#connectPort').value.trim()
  });
  if(j&&j.ok) await refreshDevices();
}

async function resetAdb(){
  mark('RESET ADB SERVER');
  const j=await api('/api/reset-adb',{});
  if(j&&j.ok) await refreshDevices();
}

function boot(){
  $('#btnTest').addEventListener('click',()=>{
    mark('TEST BUTTON');
    render($('#actionOut'),'OK\nBrowser-side button wiring works.',true);
  });
  $('#btnSettings').addEventListener('click',()=>{
    mark('OPEN SETTINGS');
    api('/api/open-settings',{});
  });
  $('#btnPair').addEventListener('click',pairDevice);
  $('#btnConnect').addEventListener('click',connectDevice);
  $('#btnRefresh').addEventListener('click',refreshDevices);
  $('#btnDisconnect').addEventListener('click',disconnectDevice);
  $('#btnReset').addEventListener('click',resetAdb);
  refreshDevices();
}

boot();
