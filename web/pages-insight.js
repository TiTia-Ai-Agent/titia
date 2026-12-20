/* API, Analytics, Logs and Status pages. */
PAGES.api = {async load(){
  const box = page('api', 'API', 'Use TiTia from your own scripts and apps. It speaks the same language as OpenAI, so most tools work by changing two settings.', true);
  const {keys} = await api('/api/keys'), reload = () => PAGES.api.load();
  const base = location.origin+'/v1';
  const sec = el('section', {class:'sec'}, el('h2', {}, 'Connection'),
    el('div', {class:'card'}, el('div', {class:'fld'}, el('span', {class:'l'}, 'Base URL'), el('div', {class:'btns', style:'flex-wrap:nowrap'}, el('span', {class:'mono', style:'flex:1;overflow-wrap:anywhere'}, base), el('button', {class:'btn ghost sm', on:{click:()=>copy(base)}}, 'Copy'))),
      el('div', {class:'fld', style:'margin:0'}, el('span', {class:'l'}, 'Model name'), el('span', {class:'mono'}, 'titia'), el('small', {}, 'Use any name; TiTia always answers with the model you set on the Models page.'))));
  box.append(sec);

  let acct = {username:'', has_password:false}; try{ acct = await api('/api/account'); }catch(e){}
  const au = input('text', acct.username || 'admin', 'User name'), cur = input('password', '', 'Current password'), n1 = input('password', '', 'New password (10 or more characters)'), n2 = input('password', '', 'New password again');
  [cur, n1, n2].forEach(i => i.setAttribute('autocomplete', 'new-password')); cur.setAttribute('autocomplete', 'current-password');
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Your login'), el('p', {class:'lead'}, acct.has_password ? 'You sign in to this web app with a user name and password. Changing the password signs every browser out.' : 'No password is set yet. On the server run: sudo titia password'),
    el('div', {class:'card'}, el('div', {class:'grid2'}, fld('User name', au), fld('Current password', cur)), el('div', {class:'grid2'}, fld('New password', n1), fld('New password again', n2)),
      el('div', {class:'btns'}, el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{
        if(n1.value !== n2.value) throw new Error('The two new passwords differ.');
        await api('/api/account/password', {method:'POST', ...jbody({username:au.value.trim(), current:cur.value, new:n1.value})});
        try{ localStorage.removeItem('titia_key'); }catch(e){}
        KEY = ''; showLogin('Password changed. Sign in with the new one.'); })}}, 'Change password')),
      el('p', {class:'muted', style:'font-size:13px;margin-top:12px'}, 'Forgot it? On the server run  sudo titia password  for a new one. The API key (sudo titia key) also signs you in.'))));

  const ks = el('section', {class:'sec'}, el('h2', {}, 'API keys'), el('p', {class:'lead'}, 'Make one key per app, so you can cancel one without touching the others. A key is shown once.'));
  const slot = el('div'); ks.append(slot);
  if(!keys.length) ks.append(el('div', {class:'empty2'}, el('b', {}, 'No keys yet'), 'Your own login key (printed when the server starts) always works. Make keys here for other apps.'));
  keys.forEach(k => ks.append(el('div', {class:'keyrow'}, el('span', {class:'l'}, k.name), el('span', {class:'mono'}, k.prefix+'\u2026'), el('span', {class:'pill'}, k.scope==='admin'?'full access':'chat only'), el('span', {class:'muted', style:'font-size:12.5px'}, 'used '+ago(k.last_used)),
    el('button', {class:'btn danger sm', on:{click:()=>ask('Cancel “'+k.name+'”?', 'Anything using this key stops working right away.', 'Cancel key', async()=>{ await api('/api/keys/'+k.id, {method:'DELETE'}); reload(); })}}, 'Cancel'))));
  const nm = input('text', '', 'e.g. Home Assistant'), sc = select([['chat','Chat only (recommended)'],['admin','Full access (can change settings)']]);
  ks.append(el('div', {class:'card', style:'border-style:dashed;margin-top:14px'}, el('h3', {}, 'Make a key'), el('div', {style:'height:10px'}), el('div', {class:'grid2'}, fld('Name', nm), fld('Access', sc)),
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const r = await api('/api/keys', {method:'POST', ...jbody({name:nm.value||'key', scope:sc.value})});
      slot.innerHTML = ''; slot.append(el('div', {class:'reveal'}, el('b', {}, 'Copy this key now. It will not be shown again.'), el('span', {class:'mono'}, r.key), el('button', {class:'btn sm', on:{click:()=>copy(r.key)}}, 'Copy key'))); nm.value=''; })}}, 'Create key'),
    el('p', {class:'muted', style:'font-size:13px;margin-top:12px'}, 'A chat key can talk to TiTia and read its memory. What TiTia may do for it (for example, run commands) is set per place on the Tools page, under “API keys”.')));
  box.append(ks);

  const code = (t, s) => el('div', {style:'margin-bottom:18px'}, el('b', {style:'font-size:14px'}, t), el('pre', {class:'code'}, s), el('button', {class:'btn ghost sm', style:'margin-top:8px', on:{click:()=>copy(s)}}, 'Copy'));
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Examples'),
    code('curl', 'curl '+base+'/chat/completions \\\n  -H "Authorization: Bearer YOUR_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d \'{"model":"titia","messages":[{"role":"user","content":"What do you remember about me?"}]}\''),
    code('Python (OpenAI library)', 'from openai import OpenAI\nclient = OpenAI(base_url="'+base+'", api_key="YOUR_KEY")\nr = client.chat.completions.create(model="titia", messages=[{"role":"user","content":"Hello"}])\nprint(r.choices[0].message.content)'),
    code('Keep one conversation going', '# the first answer carries "x_titia_session_id". Send it back as a header to continue the same chat:\ncurl '+base+'/chat/completions -H "Authorization: Bearer YOUR_KEY" \\\n  -H "X-Titia-Session-Id: SESSION_ID" -d \'{"messages":[{"role":"user","content":"And tomorrow?"}]}\''),
    code('Long jobs: start now, watch later', 'curl -X POST '+base+'/runs -H "Authorization: Bearer YOUR_KEY" -d \'{"message":"Research X and write notes"}\'\n# then follow along:\ncurl -N '+base+'/runs/RUN_ID/events -H "Authorization: Bearer YOUR_KEY"'),
    el('p', {class:'muted'}, 'Open WebUI, LobeChat and similar apps: choose “OpenAI-compatible”, paste the base URL and a key.')));
}};

PAGES.analytics = {days: 7, async load(){
  const box = page('analytics', 'Usage', 'What TiTia asked the models, and how it went.', true);
  const r = await api('/api/analytics?days='+this.days), T = r.totals, self = this;
  const seg = el('div', {class:'seg', style:'margin-bottom:22px'}); [7, 30, 90].forEach(d => seg.append(el('button', {class:self.days===d?'on':'', on:{click:()=>{ self.days = d; self.load(); }}}, 'Last '+d+' days'))); box.append(seg);
  if(!T.requests){ box.append(el('div', {class:'empty2'}, el('b', {}, 'Nothing yet'), 'Usage appears here after TiTia talks to a model. Demo mode makes no model calls.')); return; }
  box.append(el('div', {class:'tiles'}, [[num(T.requests), 'model calls'], [num(T.prompt_tokens), 'tokens sent'], [num(T.completion_tokens), 'tokens received'], [T.failed ? num(T.failed) : '0', 'failed ('+T.avg_ms+' ms average)']].map(([n, t]) => el('div', {class:'tile'}, el('div', {class:'n'}, n), el('div', {class:'t'}, t)))));
  // one series, so no legend: the heading names it. Bars are capped at 24px, rounded at the top, square on the baseline.
  let metric = 'n'; const holder = el('div'), seg2 = el('div', {class:'seg'});
  const draw = () => {
    holder.innerHTML = ''; const data = r.per_day, max = Math.max(...data.map(d => d[metric]||0), 1), step = Math.pow(10, Math.floor(Math.log10(max))), top = Math.ceil(max/step)*step;
    const bars = el('div', {class:'bars', role:'img', 'aria-label':'Bar chart by day. The table below has the same numbers.'});
    [0.5, 1].forEach(f => bars.append(el('div', {class:'yl', style:'bottom:'+(f*100)+'%'}, el('span', {}, new Intl.NumberFormat('en', {notation:'compact'}).format(top*f)))));
    data.forEach(d => { const v = d[metric]||0, tipText = d.d+': '+num(v)+(metric==='n'?' calls':' tokens'); bars.append(el('div', {class:'b', tabindex:0, 'aria-label':tipText}, el('div', {class:'tip'}, tipText), el('i', {style:'height:'+(v/top*100)+'%'}))); });
    holder.append(bars, el('div', {class:'axis'}, data.map((d, i) => el('span', {}, data.length>14 && i%Math.ceil(data.length/10) ? '' : d.d.slice(5)))));
  };
  [['n','Calls per day'],['t','Tokens per day']].forEach(([m, t]) => seg2.append(el('button', {class:m===metric?'on':'', on:{click:e=>{ metric = m; [...seg2.children].forEach(b => b.classList.toggle('on', b===e.target)); draw(); }}}, t)));
  r.per_day.forEach(d => d.t = (d.p||0)+(d.c||0));
  box.append(el('section', {class:'sec'}, seg2, el('div', {style:'height:22px'}), holder)); draw();
  const tb = el('table', {}, el('tr', {}, ['Model', 'Calls', 'Tokens in', 'Tokens out', 'Failed'].map((h, i) => el('td', {style:'color:var(--slate);font-weight:600;width:auto;'+(i?'text-align:right':'')}, h))));
  r.per_model.forEach(m => tb.append(el('tr', {}, el('td', {class:'mono', style:'width:auto;color:var(--ink);overflow-wrap:anywhere'}, m.model), [m.n, m.p, m.c, m.bad].map(v => el('td', {style:'text-align:right;width:auto'}, num(v))))));
  box.append(el('section', {class:'sec'}, el('h2', {}, 'By model'), tb));
  if(r.recent_errors.length) box.append(el('section', {class:'sec'}, el('h2', {}, 'Recent problems'), r.recent_errors.map(e => el('div', {class:'keyrow'}, el('span', {class:'mono', style:'flex:none;color:var(--slate)'}, ago(e.ts)), el('span', {class:'mono'}, e.model+': '+e.error)))));
}};

PAGES.logs = {timer: null, async load(){
  const box = page('logs', 'Logs', 'Recent events from the server. Secrets are hidden. This page refreshes itself.', true);
  const filter = input('text', '', 'Filter'), list = el('div'); box.append(filter, el('div', {style:'height:10px'}), list);
  const pull = async () => { if(document.body.dataset.tab!=='logs'){ clearInterval(this.timer); return; }
    const {logs} = await api('/api/logs?limit=300'), q = filter.value.toLowerCase(); list.innerHTML = '';
    logs.filter(l => !q || l.msg.toLowerCase().includes(q) || l.level.includes(q)).reverse().forEach(l => list.append(el('div', {class:'logline'}, el('span', {}, new Date(l.ts*1000).toLocaleTimeString([], {hour12:false})), el('span', {class:'lv '+l.level}, l.level), el('span', {class:'m2'}, l.msg))));
    if(!list.children.length) list.append(el('div', {class:'empty2'}, el('b', {}, 'Quiet'), 'Nothing logged yet.')); };
  filter.oninput = pull; clearInterval(this.timer); await pull(); this.timer = setInterval(pull, 5000);
}};

PAGES.status = {async load(){
  const box = page('status', 'Status', 'How this agent is doing right now.', true);
  const s = await api('/v1/status'), h = await api('/health/detailed');
  const rows = [['Agent', s.agent+' '+s.version], ['Model', s.demo ? 'Demo mode (no AI model; add one on the Models page)' : s.provider+' / '+s.model], ['Ready', s.ready ? 'Yes' : 'No: '+(s.problem||'')], ['Asking before risky actions', s.approvals==='manual' ? 'Yes' : 'No (off)'],
    ['Waiting for your answer', s.pending_approvals], ['Skills saved', s.skills], ['Chats', s.sessions], ['Scheduled jobs', s.jobs], ['Telegram', s.telegram ? 'On' : 'Off'], ['WhatsApp', s.whatsapp ? 'On' : 'Off'],
    ['MCP servers', s.mcp.length ? s.mcp.map(m => m.name+(m.connected ? ' ('+m.tools+' tools)' : ' (not connected)')).join(', ') : 'None'], ['Running for', Math.round(h.uptime_seconds/60)+' min']];
  const tile = (n, t) => el('div', {class:'tile'}, el('div', {class:'n', style:'font-size:22px'}, n), el('div', {class:'t'}, t));
  box.append(el('div', {class:'tiles'}, tile(s.agent+' '+s.version, 'Agent'), tile(s.ready ? 'Ready' : 'Not ready', s.demo ? 'Demo mode' : 'Model works'), tile(String(s.pending_approvals), 'Waiting for your answer'), tile(Math.round(h.uptime_seconds/60)+' min', 'Running for')));
  box.append(el('div', {class:'card'}, rows.filter(r => !['Agent','Ready','Waiting for your answer','Running for'].includes(r[0])).map(r => el('div', {class:'swrow'}, el('span', {class:'muted'}, r[0]), el('b', {style:'text-align:right;font-weight:600;overflow-wrap:anywhere'}, String(r[1]))))));
}};
