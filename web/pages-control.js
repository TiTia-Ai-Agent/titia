/* Governance, Automations, Personality, Workspace and System pages. */
const kfmt = n => n >= 1e6 ? (n/1e6).toFixed(n>=1e7?0:1)+'M' : n >= 1e4 ? Math.round(n/1e3)+'k' : num(n);
async function download(path, filename){
  const r = await fetch(path, {headers:{Authorization:'Bearer '+KEY}}); if(!r.ok){ toast('Download failed', true); return; }
  const u = URL.createObjectURL(await r.blob()), a = el('a', {href:u, download:filename}); document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(u);
}
const when = ts => new Date(ts*1000).toLocaleString([], {month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit'});

// ------------------------------------------------------------------ Governance
PAGES.govern = {async load(){
  const box = page('govern', 'Governance', 'How much TiTia may do on its own, what it may spend, and a record nobody can quietly change.', true);
  const d = await jget('/api/governance'), reload = () => PAGES.govern.load();
  const lv = {observer:['Observer', 'Looks, reads and answers. Cannot change anything.'], supervised:['Supervised', 'Does the work, and asks before anything risky. The safe default.'], full:['Full', 'Runs without asking, except the things that are always forbidden. Use on a throwaway machine.']};
  const seg = el('div', {class:'choice'}); d.levels.forEach(k => seg.append(el('button', {class:'opt'+(d.autonomy===k?' on':''), 'aria-pressed':String(d.autonomy===k), on:{click:()=>act(null, async()=>{ await jsend('/api/governance', 'PUT', {autonomy:k}); reload(); }, 'Autonomy: '+lv[k][0])}}, el('b', {}, lv[k][0]), el('span', {}, lv[k][1]))));
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Autonomy'), seg));

  const b = d.budget, pct = b.cap ? Math.min(100, Math.round(b.used*100/b.cap)) : 0;
  const cap = input('number', b.cap||0), warn = input('number', Math.round((b.warn_at||.8)*100));
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Monthly token budget'), el('p', {class:'lead'}, 'A hard stop: when the month’s tokens run out, TiTia stops calling models until '+new Date(b.resets*1000).toLocaleDateString([], {month:'long', day:'numeric'})+'. 0 means no limit.'),
    el('div', {class:'card'}, b.cap ? el('div', {class:'meter', role:'img', 'aria-label':pct+' percent used'}, el('i', {style:'width:'+pct+'%'+(b.blocked?';background:var(--danger)':pct>=b.warn_at*100?';background:var(--warn)':'')})) : null,
      el('p', {style:'margin:8px 0 14px'}, b.cap ? kfmt(b.used)+' of '+kfmt(b.cap)+' tokens used this month ('+pct+'%)'+(b.blocked?' · blocked':'') : kfmt(b.used)+' tokens used this month. No limit set.'),
      el('div', {class:'grid2'}, fld('Tokens per month', cap), fld('Warn me at (%)', warn)),
      el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/governance', 'PUT', {budget:{monthly_tokens:Number(cap.value||0), warn_at:Number(warn.value||80)/100}}); reload(); }, 'Budget saved')}}, 'Save'))));

  const rows = d.rules.slice(), list = el('div');
  const draw = () => { list.innerHTML = ''; if(!rows.length) list.append(el('p', {class:'muted'}, 'No rules. Add one to always allow, always ask about, or always refuse a tool.'));
    rows.forEach((r, i) => { const tool = input('text', r.tool, 'terminal or web_*'), pat = input('text', r.match, 'text to match, e.g. git push'), act_ = select(['allow','ask','deny'], r.action);
      tool.oninput = () => r.tool = tool.value; pat.oninput = () => r.match = pat.value; act_.onchange = () => r.action = act_.value;
      list.append(el('div', {class:'rule'}, el('span', {class:'muted'}, (i+1)+'.'), tool, pat, act_, el('button', {class:'btn danger sm', 'aria-label':'Remove rule', on:{click:()=>{ rows.splice(i, 1); draw(); }}}, '×'))); }); };
  draw();
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Rules'), el('p', {class:'lead'}, 'Checked top to bottom; the first match wins. The match is a pattern (regular expression) tested against what the tool is about to do. Commands that wipe the machine are refused whatever you write here.'),
    el('div', {class:'card'}, list, el('div', {class:'btns'}, el('button', {class:'btn ghost sm', on:{click:()=>{ rows.push({tool:'terminal', match:'', action:'ask'}); draw(); }}}, 'Add a rule'),
      el('button', {class:'btn sm', on:{click:e=>act(e.target, async()=>{ await jsend('/api/governance', 'PUT', {rules:rows}); reload(); }, 'Rules saved')}}, 'Save rules')))));

  const au = d.audit, items = (await jget('/api/audit?n=60')).items;
  const tb = el('div', {class:'audit'}); items.forEach(r => tb.append(el('div', {class:'arow'}, el('span', {class:'mono t'}, when(r.ts)), el('span', {class:'pill'}, r.kind), el('span', {class:'a'}, r.actor), el('span', {class:'mono det'}, Object.entries(r.detail||{}).map(([k, v]) => k+'='+String(v).slice(0, 60)).join('  ')))));
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Audit log'), el('p', {class:'lead'}, 'Every tool call, setting change, webhook and card move is written to a chain: each line carries a fingerprint of the one before. Editing or removing a line breaks the chain, and the check below shows where. It shows tampering; it cannot stop someone who can rewrite the whole file.'),
    el('div', {class:'card'}, el('div', {class:'top'}, el('p', {style:'margin:0'}, au.ok ? el('span', {class:'pill ok'}, 'Chain intact') : el('span', {class:'pill bad'}, 'Chain broken at entry '+au.broken_at+': '+au.reason), ' '+num(au.entries)+' entries'+(au.enabled?'':' · logging is off')),
      el('div', {class:'btns'}, el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ const r = await jget('/api/audit/verify'); toast(r.ok ? 'Chain intact: '+num(r.entries)+' entries' : 'Broken at '+r.broken_at, !r.ok); })}}, 'Check now'), el('button', {class:'btn ghost sm', on:{click:()=>download('/api/audit/export', 'titia-audit.jsonl')}}, 'Download'))),
      au.head ? el('p', {class:'mono muted', style:'font-size:11.5px;overflow-wrap:anywhere;margin:10px 0 0'}, 'Latest fingerprint '+au.head) : null),
    items.length ? tb : el('div', {class:'empty2'}, el('b', {}, 'Nothing recorded yet'), 'Entries appear as TiTia works.')));
}};

// ------------------------------------------------------------------ Automations
PAGES.auto = {async load(){
  const box = page('auto', 'Automations', 'Things that happen without you typing: a heartbeat that checks on things, webhooks that talk to other services, and hooks that run when something happens.', true);
  const [hb, hk] = await Promise.all([jget('/api/heartbeat'), jget('/api/hooks')]), reload = () => PAGES.auto.load();
  const c = hb.config, on = swtch(c.enabled, async v => { await jsend('/api/heartbeat', 'PUT', {enabled:v}); }, 'Heartbeat');
  const every = input('number', c.every_minutes), from = input('text', c.active_from), to = input('text', c.active_to), dest = input('text', c.deliver_to, 'telegram:123456789'), file = el('textarea', {rows:'7', spellcheck:'false'}); file.value = hb.file;
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Heartbeat'), el('p', {class:'lead'}, 'TiTia wakes up every so often, goes through your checklist, and tells you only if something needs you. Each wake-up is one short model run, so choose the interval with your budget in mind.'),
    el('div', {class:'card'}, el('div', {class:'swrow'}, el('div', {}, el('b', {}, 'Wake up on a schedule'), el('span', {class:'d'}, c.last_run ? 'Last beat '+ago(c.last_run)+(c.last_result==='ok' ? ': all fine' : c.last_result==='message' ? ': sent a message' : '') : 'Has not run yet')), on),
      el('div', {class:'grid3'}, fld('Every (minutes)', every), fld('From', from, 'Local time, like 08:00'), fld('Until', to)), fld('Send alerts to', dest, 'Leave empty to only keep them as a chat in your list. Use telegram:CHAT_ID or whatsapp:NUMBER.'),
      fld('Checklist (HEARTBEAT.md)', file, 'Plain sentences, one per line. Lines starting with # are ignored.'),
      hb.items.length ? null : el('p', {class:'muted'}, 'The checklist has no items yet, so nothing runs.'),
      el('div', {class:'btns'}, el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/heartbeat', 'PUT', {every_minutes:Number(every.value), active_from:from.value, active_to:to.value, deliver_to:dest.value.trim(), file:file.value}); reload(); }, 'Saved')}}, 'Save'),
        el('button', {class:'btn ghost', on:{click:e=>act(e.target, async()=>{ e.target.textContent = 'Checking...'; const r = await jsend('/api/heartbeat/run', 'POST', {}); toast(!r.ran ? r.reason : r.quiet ? 'All fine. Nothing to report.' : 'TiTia has something to tell you', !r.ran); reload(); })}}, 'Run one now')),
      c.last_text ? el('div', {class:'reveal', style:'margin-top:14px'}, el('b', {}, 'Last message'), el('span', {}, c.last_text)) : null)));

  const bsec = el('section', {class:'sec'}, el('h2', {}, 'Batch'), el('p', {class:'lead'}, 'Give TiTia a list of prompts, one per line, and it answers each in its own chat. Anything that would need your approval is refused, because nobody is there to say yes. The token budget still applies.'));
  const bl = await jget('/api/batch'), bta = el('textarea', {rows:'5', placeholder:'Summarise https://example.com/a\nTranslate “good morning” into French\nWrite a two-line product blurb for green tea'}), bname = input('text', '', 'Optional name'), bw = select([['1','One at a time'],['2','Two at a time'],['3','Three at a time']], '1');
  const running = bl.batches.find(b => b.status==='running');
  bsec.append(el('div', {class:'card'}, el('div', {class:'grid2'}, fld('Name', bname), fld('Speed', bw, 'More at once is faster and uses the budget faster.')), fld('Prompts', bta),
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/batch', 'POST', {name:bname.value, workers:Number(bw.value), prompts:bta.value.split('\n')}); toast('Started '+r.total+' prompts'); reload(); })}}, 'Run batch')));
  bl.batches.slice(0, 8).forEach(b => bsec.append(el('div', {class:'keyrow'}, el('span', {class:'l', style:'flex:1;font-weight:600'}, b.name), el('span', {class:'pill '+(b.status==='done'?'ok':b.status==='running'?'':'warn')}, b.status),
    el('span', {class:'muted', style:'font-size:12.5px'}, b.done+' of '+b.total+(b.errors ? ' · '+b.errors+' failed' : '')+' · '+ago(b.created)),
    b.status==='running' ? el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ await jsend('/api/batch/'+b.id+'/stop', 'POST', {}); reload(); })}}, 'Stop') : null,
    el('button', {class:'btn ghost sm', on:{click:async()=>{ const r = await jget('/api/batch/'+b.id); modal(b.name, el('div', {}, ...r.items.map(i => el('div', {class:'card flat hit'}, el('b', {}, i.n+'. '+i.prompt.slice(0, 120)), el('p', {}, i.status==='done' ? i.reply.slice(0, 600) : (i.error || i.status))))), close => [el('button', {class:'btn ghost', on:{click:()=>download('/api/batch/'+b.id+'/download?format=csv', b.id+'.csv')}}, 'Download CSV'), el('button', {class:'btn', on:{click:close}}, 'Close')]); }}}, 'Results'),
    b.status!=='running' ? el('button', {class:'btn danger sm', on:{click:()=>ask('Delete this batch?', 'The results are removed.', 'Delete', async()=>{ await api('/api/batch/'+b.id, {method:'DELETE'}); reload(); })}}, 'Delete') : null)));
  box.append(bsec);
  if(running){ clearTimeout(window._batchPoll); window._batchPoll = setTimeout(() => { if(document.getElementById('p-auto') && document.getElementById('p-auto').classList.contains('on')) reload(); }, 4000); }

  const out = el('section', {class:'sec'}, el('h2', {}, 'Send events to another service'), el('p', {class:'lead'}, 'TiTia posts a signed message to a web address when something happens (a chat finishes, a goal is done, a card is blocked). The signature lets the receiver check it came from you.'));
  if(!hk.outbound.length) out.append(el('div', {class:'empty2'}, el('b', {}, 'No outgoing webhooks'), 'Add one to be told when a long job is done.'));
  hk.outbound.forEach(o => out.append(el('div', {class:'keyrow'}, el('span', {class:'mono', style:'flex:1;overflow-wrap:anywhere'}, o.url), el('span', {class:'muted', style:'font-size:12.5px'}, o.events.join(', ')),
    el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/hooks/outbound/'+o.id+'/test', 'POST', {}); toast(r.ok ? 'The other side answered '+(r.status||'OK') : (r.error||'It did not answer'), !r.ok); })}}, 'Test'),
    el('button', {class:'btn danger sm', on:{click:()=>ask('Remove this webhook?', 'TiTia stops sending events to it.', 'Remove', async()=>{ await api('/api/hooks/outbound/'+o.id, {method:'DELETE'}); reload(); })}}, 'Remove'))));
  const url = input('text', '', 'https://example.com/titia-events'), evs = new Set(['agent:end']), chipbox = el('div', {class:'chips'});
  const drawEv = () => { chipbox.innerHTML = ''; hk.events.filter(e => e!=='test').forEach(e => chipbox.append(el('button', {type:'button', class:'chip'+(evs.has(e)?' on':''), 'aria-pressed':String(evs.has(e)), on:{click:()=>{ evs.has(e) ? evs.delete(e) : evs.add(e); drawEv(); }}}, e))); }; drawEv();
  out.append(el('div', {class:'card', style:'border-style:dashed;margin-top:12px'}, fld('Address', url), fld('Events', chipbox), el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/hooks/outbound', 'POST', {url:url.value, events:[...evs]}); secretBox('Signing secret', r.secret); reload(); })}}, 'Add webhook')));
  box.append(out);

  const inn_ = el('section', {class:'sec'}, el('h2', {}, 'Let other services call TiTia'), el('p', {class:'lead'}, 'Each one is a private address. When a service posts to it (GitHub, a form, a monitor), TiTia runs your prompt with the message treated as untrusted data. Add the secret to the sender so TiTia can verify it.'));
  hk.inbound.forEach(i => inn_.append(el('div', {class:'card'}, el('div', {class:'top'}, el('div', {}, el('h3', {}, i.name), el('p', {class:'mono', style:'overflow-wrap:anywhere'}, location.origin+i.path), el('p', {class:'meta'}, 'Prompt: '+i.prompt.slice(0, 140)+(i.deliver ? ' · sends the result to '+i.deliver : ''))),
    el('div', {class:'btns'}, el('button', {class:'btn ghost sm', on:{click:()=>copy(location.origin+i.path)}}, 'Copy address'), el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/hooks/inbound/'+i.name+'/rotate', 'POST', {}); secretBox('New secret', r.secret); })}}, 'New secret'),
      el('button', {class:'btn danger sm', on:{click:()=>ask('Remove “'+i.name+'”?', 'The address stops working.', 'Remove', async()=>{ await api('/api/hooks/inbound/'+i.name, {method:'DELETE'}); reload(); })}}, 'Remove'))))));
  const nm = input('text', '', 'github-issues'), pr = el('textarea', {rows:'3', placeholder:'When this arrives, summarise it in two lines and tell me if it needs action.'}), dl = input('text', '', 'telegram:123456789 (optional)');
  inn_.append(el('div', {class:'card', style:'border-style:dashed'}, el('div', {class:'grid2'}, fld('Name', nm, 'Becomes the last part of the address.'), fld('Send the result to', dl)), fld('What TiTia should do', pr), el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/hooks/inbound', 'POST', {name:nm.value, prompt:pr.value, deliver:dl.value.trim()}); secretBox('Secret for '+nm.value, r.secret); reload(); })}}, 'Add')));
  box.append(inn_);

  const sh = hk.shell.slice(), sl = el('div');
  const drawSh = () => { sl.innerHTML = ''; if(!sh.length) sl.append(el('p', {class:'muted'}, 'None. A shell hook runs a command on this machine when an event happens, for example to veto a tool call.'));
    sh.forEach((r, i) => { const ev = select(hk.events, r.event), mt = input('text', r.match, 'tool name (optional)'), cm = input('text', r.command, 'path/to/script.sh'), oe = select([['allow','if it fails, carry on'],['block','if it fails, block']], r.on_error);
      ev.onchange = () => r.event = ev.value; mt.oninput = () => r.match = mt.value; cm.oninput = () => r.command = cm.value; oe.onchange = () => r.on_error = oe.value;
      sl.append(el('div', {class:'rule shell'}, ev, mt, cm, oe, el('button', {class:'btn danger sm', 'aria-label':'Remove', on:{click:()=>{ sh.splice(i, 1); drawSh(); }}}, '×'))); }); }; drawSh();
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Commands on events'), el('p', {class:'lead'}, 'These run on this machine, so only add scripts you wrote. For tool:before, exit code 2 blocks the call.'), el('div', {class:'card'}, sl,
    el('div', {class:'btns'}, el('button', {class:'btn ghost sm', on:{click:()=>{ sh.push({event:'tool:before', match:'', command:'', timeout:10, on_error:'allow'}); drawSh(); }}}, 'Add'), el('button', {class:'btn sm', on:{click:e=>act(e.target, async()=>{ await jsend('/api/hooks/shell', 'PUT', {rules:sh}); reload(); }, 'Saved')}}, 'Save')))));
  if(hk.deliveries.length){ const dv = el('div', {class:'audit'}); hk.deliveries.slice(0, 12).forEach(x => dv.append(el('div', {class:'arow'}, el('span', {class:'mono t'}, when(x.ts)), el('span', {class:'pill '+(x.ok?'ok':'bad')}, x.ok?'sent':'failed'), el('span', {class:'a'}, x.event), el('span', {class:'mono det'}, x.target+(x.error?'  '+x.error:'')))));
    box.append(el('section', {class:'sec'}, el('h2', {}, 'Recent deliveries'), dv)); }
}};
function secretBox(title, secret){
  modal(title, el('div', {}, el('p', {}, 'Copy it now. It is not shown again.'), el('pre', {class:'code', style:'overflow-wrap:anywhere;white-space:pre-wrap'}, secret)), close => [el('button', {class:'btn', on:{click:()=>copy(secret)}}, 'Copy'), el('button', {class:'btn ghost', on:{click:close}}, 'Done')]);
}

// ------------------------------------------------------------------ Personality
PAGES.persona = {async load(){
  const box = page('persona', 'Personality', 'How TiTia sounds, and what it knows about the work in this folder. Switch a personality in any chat with /personality.', true);
  const [pd, cx, vault] = await Promise.all([jget('/api/personas'), jget('/api/context'), jget('/api/vault')]), reload = () => PAGES.persona.load();
  const sec = el('section', {class:'sec'}, el('h2', {}, 'Personalities'), el('p', {class:'lead'}, 'Default for new chats: '+(pd.default || 'none')+'. It changes the style, never the rules.'));
  Object.entries(pd.personas).forEach(([k, v]) => sec.append(el('div', {class:'keyrow'}, el('b', {style:'min-width:92px'}, k), el('span', {style:'flex:1;color:var(--muted);font-size:13.5px'}, v.text.slice(0, 110)+(v.text.length>110?'…':'')), v.builtin ? el('span', {class:'pill'}, 'built in') : el('button', {class:'btn danger sm', on:{click:()=>act(null, async()=>{ await api('/api/personas/'+k, {method:'DELETE'}); reload(); })}}, 'Delete'),
    el('button', {class:'btn ghost sm', on:{click:()=>act(null, async()=>{ await jsend('/api/personas-default', 'PUT', {name: pd.default===k ? 'none' : k}); reload(); })}}, pd.default===k ? 'Not default' : 'Make default'))));
  const nm = input('text', '', 'pirate'), tx = el('textarea', {rows:'3', placeholder:'Talk like a friendly pirate. Keep facts correct.'});
  sec.append(el('div', {class:'card', style:'border-style:dashed;margin-top:14px'}, el('div', {class:'grid2'}, fld('Name', nm)), fld('How should it sound?', tx), el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/personas/'+nm.value.trim().toLowerCase(), 'PUT', {text:tx.value}); reload(); }, 'Saved')}}, 'Save personality')));
  box.append(sec);
  const ta = el('textarea', {rows:'8', spellcheck:'false', placeholder:'e.g. This folder is the shop website. Use PHP 8. Run tests with ./run-tests.sh. Never edit /vendor.'}); ta.value = cx.text;
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Project notes (AGENTS.md)'), el('p', {class:'lead'}, 'Read at the start of every new chat, like a briefing. First '+num(cx.cap)+' characters are used.'), el('div', {class:'card'}, ta, el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/context', 'PUT', {text:ta.value}); toast(r.cut ? 'Saved. Only the first part will be read.' : 'Saved'); })}}, 'Save'))));

  const dr = el('section', {class:'sec'}, el('h2', {}, 'Tidy memory'), el('p', {class:'lead'}, 'TiTia reads what you said in recent chats, finds lasting facts, and proposes a cleaner version of its notes. You see both versions; nothing changes until you accept, and the old text can be put back.'));
  const days = select([['7','Last 7 days'],['14','Last 14 days'],['30','Last 30 days']], '14'), out = el('div');
  dr.append(el('div', {class:'card'}, el('div', {class:'btns'}, days, el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ e.target.textContent = 'Reading...'; const r = await jsend('/api/dream/propose', 'POST', {days:Number(days.value)}); out.innerHTML = '';
    if(!r.changed){ out.append(el('p', {class:'muted', style:'margin-top:12px'}, r.message)); return; }
    const mk = (t, s) => el('div', {}, el('b', {style:'font-size:13px'}, t), el('pre', {class:'code', style:'white-space:pre-wrap'}, s || '(empty)'));
    out.append(el('div', {class:'cmp'}, mk('Now: work notes', r.current.memory), mk('Proposed: work notes', r.proposed.memory), mk('Now: about you', r.current.user), mk('Proposed: about you', r.proposed.user)),
      el('div', {class:'btns', style:'margin-top:12px'}, el('button', {class:'btn', on:{click:e2=>act(e2.target, async()=>{ await jsend('/api/dream/apply', 'POST', {memory:r.proposed.memory, user:r.proposed.user}); out.innerHTML = ''; toast('Memory updated'); reload(); })}}, 'Accept'), el('button', {class:'btn ghost', on:{click:()=>{ out.innerHTML = ''; }}}, 'Discard'))); })}}, 'Look at my chats')), out));
  const hv = (await jget('/api/dream/history')).versions; if(hv.length) dr.append(el('p', {class:'muted', style:'font-size:13px'}, 'Earlier versions: ', hv.slice(0, 4).map(v => el('button', {class:'lnk', style:'margin-right:10px', on:{click:()=>ask('Put back '+v+'?', 'Your current notes are saved first, so this can be undone too.', 'Put back', async()=>{ await jsend('/api/dream/restore', 'POST', {version:v}); toast('Restored'); })}}, v))));
  box.append(dr);

  const vs = el('section', {class:'sec'}, el('h2', {}, 'Vault'), el('p', {class:'lead'}, 'Keys TiTia can use but never read. It asks for “secret github”, TiTia adds the key to the request, and only to the websites you list. Values are stored in a file only you can read (not encrypted), so keep your data folder private.'));
  vault.secrets.forEach(s => vs.append(el('div', {class:'keyrow'}, el('b', {style:'min-width:90px'}, s.name), el('span', {class:'mono', style:'flex:1;overflow-wrap:anywhere'}, s.hosts.join(', ')), el('span', {class:'muted mono'}, s.hint), el('span', {class:'muted', style:'font-size:12.5px'}, s.last_used ? 'used '+ago(s.last_used) : 'never used'),
    el('button', {class:'btn danger sm', on:{click:()=>ask('Remove “'+s.name+'”?', 'TiTia can no longer use it.', 'Remove', async()=>{ await api('/api/vault/'+s.name, {method:'DELETE'}); reload(); })}}, 'Remove'))));
  const vn = input('text', '', 'github'), vv = input('password', '', 'the key or token'), vh = input('text', '', 'api.github.com'), vhd = input('text', 'Authorization'), vpf = input('text', 'Bearer ');
  vs.append(el('div', {class:'card', style:'border-style:dashed;margin-top:12px'}, el('div', {class:'grid2'}, fld('Name', vn), fld('Value', vv)), fld('Only send it to these websites', vh, 'Separate several with commas. *.example.com works.'), el('div', {class:'grid2'}, fld('Header', vhd), fld('Starts with', vpf, 'Leave empty if the header holds only the key.')),
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/vault/'+vn.value.trim(), 'PUT', {value:vv.value, hosts:vh.value.split(',').map(x => x.trim()).filter(Boolean), header:vhd.value.trim(), prefix:vpf.value}); vv.value=''; reload(); }, 'Stored')}}, 'Store secret')));
  box.append(vs);
}};

// ------------------------------------------------------------------ Workspace (checkpoints + files)
PAGES.workspace = {async load(){
  const box = page('workspace', 'Workspace', 'The folder TiTia works in. Before it changes files, a snapshot is saved, so any change can be undone.', true);
  const [cp, ws] = await Promise.all([jget('/api/checkpoints'), jget('/api/workspace')]), reload = () => PAGES.workspace.load();
  const sec = el('section', {class:'sec'}, el('h2', {}, 'Snapshots'), el('p', {class:'lead'}, cp.enabled ? 'Taken automatically before the first change in each turn. The newest '+cp.keep+' are kept ('+Math.round(cp.size/1024)+' KB used).' : 'Automatic snapshots are turned off.'));
  if(!cp.items.length) sec.append(el('div', {class:'empty2'}, el('b', {}, 'No snapshots yet'), 'They appear when TiTia first changes a file.'));
  cp.items.forEach(c => sec.append(el('div', {class:'keyrow'}, el('span', {class:'mono'}, '#'+c.id), el('span', {style:'flex:1'}, c.label || '—'), el('span', {class:'muted', style:'font-size:12.5px'}, ago(c.ts)+' · '+c.files+' files'),
    el('button', {class:'btn ghost sm', on:{click:async()=>{ const r = await jget('/api/checkpoints/'+c.id+'/diff'); const lines = [...(r.changed||[]).map(x => 'changed  '+x), ...(r.added||[]).map(x => 'new      '+x), ...(r.removed||[]).map(x => 'deleted  '+x)]; modal('Since snapshot #'+c.id, el('pre', {class:'code'}, lines.length ? lines.join('\n') : 'No differences.'), close => [el('button', {class:'btn', on:{click:close}}, 'Close')]); }}}, 'What changed'),
    el('button', {class:'btn ghost sm', on:{click:()=>ask('Go back to #'+c.id+'?', 'Your files return to how they were then. A snapshot of the current state is taken first, so you can undo this.', 'Go back', async()=>{ await jsend('/api/checkpoints/'+c.id+'/restore', 'POST', {}); toast('Restored'); reload(); })}}, 'Go back'))));
  sec.append(el('div', {class:'btns', style:'margin-top:12px'}, el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/checkpoints', 'POST', {label:'saved by you'}); reload(); }, 'Snapshot saved')}}, 'Save a snapshot now'), el('button', {class:'btn ghost', on:{click:e=>act(e.target, async()=>{ await jsend('/api/checkpoints-prune', 'POST', {}); reload(); }, 'Old snapshots cleaned')}}, 'Clean up')));
  box.append(sec);
  const files = el('section', {class:'sec'}, el('h2', {}, 'Files'), el('p', {class:'lead'}, 'Read only. TiTia creates and edits them; you can look.'));
  const listing = el('div'), view = el('pre', {class:'code', style:'display:none;max-height:44vh;overflow:auto;white-space:pre-wrap'});
  const open = async (path) => { const r = await jget('/api/workspace?path='+encodeURIComponent(path)); listing.innerHTML = '';
    if(path) listing.append(el('button', {class:'frow', on:{click:()=>open(path.split('/').slice(0, -1).join('/'))}}, '↩ ', '..'));
    if(!r.items.length) listing.append(el('p', {class:'muted'}, 'Empty. Ask TiTia to make something here.'));
    r.items.forEach(f => listing.append(el('button', {class:'frow', on:{click:async()=>{ const p2 = (path ? path+'/' : '')+f.name; if(f.dir) open(p2); else { try{ const t = await jget('/api/workspace/file?path='+encodeURIComponent(p2)); view.style.display = 'block'; view.textContent = p2+'\n\n'+t.text; }catch(e){ toast(e.message, true); } } }}}, f.dir ? '📁 ' : '', f.name, el('span', {class:'muted'}, f.dir ? '' : Math.max(1, Math.round(f.size/1024))+' KB')))); };
  files.append(listing, view); box.append(files); open('');
}};

// ------------------------------------------------------------------ System
PAGES.system = {async load(){
  const box = page('system', 'System', 'Is everything healthy, and a copy of everything in case it is not.', true);
  const [dr, bk] = await Promise.all([jget('/api/doctor'), jget('/api/backups')]), reload = () => PAGES.system.load();
  const mark = {ok:'ok', warn:'warn', fail:'bad'}, word = {ok:'Healthy', warn:'Needs a look', fail:'Needs fixing'};
  const sec = el('section', {class:'sec'}, el('h2', {}, 'Health check ', el('span', {class:'pill '+mark[dr.status]}, word[dr.status])), el('p', {class:'lead'}, dr.counts.ok+' fine · '+dr.counts.warn+' to look at · '+dr.counts.fail+' to fix'));
  dr.checks.sort((a, b) => ['fail','warn','ok'].indexOf(a.status) - ['fail','warn','ok'].indexOf(b.status)).forEach(c => sec.append(el('div', {class:'chk'}, el('span', {class:'pill '+mark[c.status]}, c.status==='ok'?'ok':c.status==='warn'?'look':'fix'), el('div', {}, el('b', {}, c.title), c.detail ? el('p', {class:'muted'}, c.detail) : null, c.fix ? el('p', {class:'fix'}, c.fix) : null))));
  sec.append(el('button', {class:'btn ghost', style:'margin-top:10px', on:{click:reload}}, 'Check again'));
  box.append(sec);
  const secs = el('section', {class:'sec'}, el('h2', {}, 'Backups'), el('p', {class:'lead'}, 'One zip with memory, skills, chats, settings, team, board and knowledge. Keys and the vault are left out unless you tick the box, so a normal backup is safe to keep in cloud storage. After restoring one, add your model keys again. The last 10 are kept.'));
  const withSecrets = el('input', {type:'checkbox', id:'wsec'}), label = input('text', '', 'Optional note');
  secs.append(el('div', {class:'card'}, fld('Note', label), el('div', {class:'swrow', style:'border:0;padding:4px 0 12px'}, el('label', {for:'wsec'}, el('b', {}, 'Include keys and secrets'), el('span', {class:'d'}, 'Only if you will store this zip somewhere private.')), withSecrets),
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ e.target.textContent = 'Copying...'; await jsend('/api/backups', 'POST', {include_secrets:withSecrets.checked, label:label.value}); reload(); }, 'Backup made')}}, 'Back up now')));
  if(!bk.backups.length) secs.append(el('div', {class:'empty2'}, el('b', {}, 'No backups yet'), 'Make one before you change anything big.'));
  bk.backups.forEach(b => secs.append(el('div', {class:'keyrow'}, el('span', {style:'flex:1;min-width:0'}, el('b', {class:'mono', style:'font-size:12.5px'}, b.name), el('br'), el('span', {class:'muted', style:'font-size:12.5px'}, b.broken ? 'damaged' : ago(b.created)+' · '+(b.size/1048576).toFixed(1)+' MB · '+b.files+' files · '+(b.secrets_included ? 'with secrets' : 'no secrets')+(b.label ? ' · '+b.label : ''))),
    el('button', {class:'btn ghost sm', on:{click:()=>download('/api/backups/'+b.name+'/download', b.name)}}, 'Download'),
    el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/backups/'+b.name+'/verify', 'POST', {}); toast('Checked '+r.files+' files: all match'); })}}, 'Check'),
    el('button', {class:'btn ghost sm', on:{click:()=>ask('Restore this backup?', 'Files in it replace the ones here. The audit log is never rolled back. A full copy of the current state is saved first, so you can undo.', 'Restore', async()=>{ const r = await jsend('/api/backups/'+b.name+'/restore', 'POST', {}); toast('Restored '+r.restored+' files. Safety copy: '+r.safety_backup); reload(); })}}, 'Restore'),
    el('button', {class:'btn danger sm', 'aria-label':'Delete backup', on:{click:()=>ask('Delete this backup?', 'It is removed for good.', 'Delete', async()=>{ await api('/api/backups/'+b.name, {method:'DELETE'}); reload(); })}}, '×'))));
  box.append(secs);
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Export'), el('p', {class:'lead'}, 'All chats as one JSONL file (one conversation per line), the format used to train and test models.'), el('button', {class:'btn ghost', on:{click:()=>download('/api/export/trajectories', 'titia-chats.jsonl')}}, 'Download chats')));
}};
