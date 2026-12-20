/* Small helpers shared by the dashboard pages. No framework: el() builds DOM safely (text is never parsed as HTML). */
const PAGES = {};
function el(tag, attrs, ...kids){
  const e = document.createElement(tag);
  for(const [k, v] of Object.entries(attrs||{})){
    if(v==null || v===false) continue;
    if(k==='class') e.className = v; else if(k==='on') for(const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else if(k==='html') e.innerHTML = v; else if(v===true) e.setAttribute(k, ''); else e.setAttribute(k, v);
  }
  for(const c of kids.flat(9)){ if(c==null || c===false) continue; e.append(c.nodeType ? c : document.createTextNode(String(c))); }
  return e;
}
function toast(msg, bad){
  const t = el('div', {class:'toast'+(bad?' bad':''), role:'status'}, msg); document.body.append(t); setTimeout(()=>t.remove(), bad?5200:2400);
}
const jbody = o => ({body: JSON.stringify(o)});
async function act(btn, fn, ok){
  const label = btn && btn.textContent; if(btn) btn.disabled = true;
  try{ const r = await fn(); if(ok) toast(ok); return r; }
  catch(e){ if(e.message!=='401') toast(e.message, true); }
  finally{ if(btn){ btn.disabled = false; btn.textContent = label; } }
}
function swtch(on, onchange, label){
  const b = el('button', {class:'sw', role:'switch', 'aria-checked':String(!!on), 'aria-label':label||'toggle', type:'button'});
  b.onclick = async () => { const v = b.getAttribute('aria-checked')!=='true'; b.setAttribute('aria-checked', String(v)); try{ await onchange(v); }catch(e){ b.setAttribute('aria-checked', String(!v)); toast(e.message, true); } };
  return b;
}
function fld(label, input, hint){ return el('div', {class:'fld'}, el('label', {}, label), input, hint ? el('small', {}, hint) : null); }
function input(type, value, ph){ const i = el('input', {type, placeholder:ph||''}); if(value!=null) i.value = value; i.autocomplete = 'off'; i.spellcheck = false; return i; }
function select(options, value){
  const s = el('select'); options.forEach(o => { const [v, t] = Array.isArray(o) ? o : [o, o]; s.append(el('option', {value:v}, t)); }); if(value!=null) s.value = value; return s;
}
function modal(title, body, buttons){
  const m = el('div', {class:'modal', on:{click:e=>{ if(e.target===m) m.remove(); }}}, el('div', {class:'box2', role:'dialog', 'aria-label':title}, el('h3', {}, title), body, el('div', {class:'btns'}, buttons(() => m.remove()))));
  document.body.append(m); return m;
}
function ask(title, text, okLabel, fn){
  modal(title, el('p', {}, text), close => [el('button', {class:'btn danger', on:{click:async()=>{ close(); await fn(); }}}, okLabel), el('button', {class:'btn ghost', on:{click:close}}, 'Cancel')]);
}
async function copy(text){ try{ await navigator.clipboard.writeText(text); toast('Copied'); }catch(e){ toast('Select the text and copy it', true); } }
const ago = ts => { if(!ts) return 'never'; const s = Math.max(0, Date.now()/1000 - ts); return s<90?'just now':s<5400?Math.round(s/60)+' min ago':s<129600?Math.round(s/3600)+' h ago':Math.round(s/86400)+' days ago'; };
const inn = s => { const d = s - Date.now()/1000; return d<90?'in a minute':d<5400?'in '+Math.round(d/60)+' min':d<129600?'in '+Math.round(d/3600)+' h':'in '+Math.round(d/86400)+' days'; };
const num = n => (n||0).toLocaleString();
function page(id, title, sub, wide){ // fills a pane and returns the container
  const root = $('#p-'+id); root.innerHTML = '';
  const box = el('div', {class:'in'}, el('h1', {}, title), sub ? el('p', {class:'sub'}, sub) : null);
  root.append(el('div', {class:'page'+(wide?' wide':'')}, box)); return box;
}
