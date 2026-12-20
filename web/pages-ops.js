/* Tools, Scheduler and Channels pages. */
const TOOLSETS = {
  web:['Web','Search the web and read pages'], file:['Files','Read and write files in TiTia\u2019s own workspace folder'], terminal:['Terminal','Run shell commands'], code:['Code','Run short Python scripts'],
  memory:['Memory','Save notes about you'], skills:['Skills','Save and use repeatable routines'], history:['Past chats','Search old conversations'], todo:['Checklist','Keep a to-do list while working'],
  clarify:['Questions','Ask you a question when stuck'], delegation:['Helpers','Hand work to helper agents in parallel'], cron:['Scheduling','Create scheduled jobs'], messaging:['Messaging','Send messages on Telegram or WhatsApp'], mcp:['MCP tools','Tools from connected MCP servers']};
const RISKY = new Set(['terminal','code','file','messaging','cron']);
const PLATS = [['web','In this app'],['api','API keys'],['telegram','Telegram'],['whatsapp','WhatsApp'],['cron','Scheduled jobs']];

PAGES.tools = {async load(){
  const box = page('tools', 'Tools and safety', 'Decide what TiTia may do, where, and when it has to ask you first.', true);
  const {settings: S, toolsets_available} = await api('/api/config');
  const save = async (patch, msg) => { await api('/api/config', {method:'PUT', ...jbody(patch)}); toast(msg||'Saved'); };

  // approvals
  const ap = S.approvals, tm = input('number', ap.timeout), allow = el('textarea', {rows:4, spellcheck:'false', placeholder:'One per line. * matches anything.\nExample: git status*'}); allow.value = (S.command_allowlist||[]).join('\n');
  const mode = el('div', {class:'seg'}); [['manual','Ask me first'],['off','Never ask']].forEach(([v, t]) => mode.append(el('button', {class:ap.mode===v?'on':'', type:'button', on:{click:async e=>{
    const go = async () => { try{ await save({approvals:{mode:v}}); [...mode.children].forEach(b => b.classList.toggle('on', b===e.target)); }catch(er){ toast(er.message, true); } };
    v==='off' ? ask('Let TiTia run risky commands without asking?', 'Deleting files, installing software or sending data out will happen immediately. A short list of destructive commands (like wiping the whole system) stays blocked no matter what.', 'Turn off asking', go) : go(); }}}, t)));
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Asking before risky actions'),
    el('p', {class:'lead'}, 'When TiTia wants to delete files, install software, send data out or run unusual code, it pauses and asks you. On Telegram and WhatsApp you answer by replying yes or no.'),
    el('div', {class:'card'}, el('div', {class:'swrow'}, el('div', {}, el('b', {}, 'Risky commands'), el('span', {class:'d'}, 'Never allowed, in any setting: wiping the system, formatting disks, piping downloads into a shell.')), mode),
      el('div', {class:'grid2', style:'margin-top:10px'}, fld('Wait for your answer (seconds)', tm, 'No answer means no.'),
        fld('Scheduled jobs', select([['deny','Deny risky commands'],['approve','Allow them']], ap.cron_mode), 'Nobody is there to answer, so the safe choice is deny.')),
      fld('Always allowed commands', allow, 'Commands matching these lines never ask. Pressing “always” on a request adds the command here.'),
      el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const sel = box.querySelectorAll('.sec')[0].querySelector('select'); await save({approvals:{timeout:parseFloat(tm.value)||120, cron_mode:sel.value}, command_allowlist:allow.value.split('\n').map(x=>x.trim()).filter(Boolean)}); })}}, 'Save'))));

  // toolsets matrix
  const eff = p => S.toolsets[p] || S.toolsets.default || [];
  const tbl = el('table', {class:'tgrid'}), head = el('tr', {}, el('th', {}, 'What TiTia can use')); PLATS.forEach(([, t]) => head.append(el('th', {}, t))); tbl.append(head);
  Object.keys(TOOLSETS).forEach(ts => {
    const row = el('tr', {}, el('td', {}, el('b', {}, TOOLSETS[ts][0]), RISKY.has(ts) ? ' ' : null, RISKY.has(ts) ? el('span', {class:'pill warn'}, 'powerful') : null, el('small', {}, TOOLSETS[ts][1])));
    PLATS.forEach(([p]) => { const cb = el('input', {type:'checkbox', 'aria-label':TOOLSETS[ts][0]+' on '+p}); cb.checked = eff(p).includes(ts);
      cb.onchange = () => act(null, async()=>{ const cur = new Set(eff(p)); cb.checked ? cur.add(ts) : cur.delete(ts); const list = Object.keys(TOOLSETS).filter(x => cur.has(x)); S.toolsets[p] = list; await save({toolsets:{[p]:list}}); }).catch(()=>{});
      row.append(el('td', {}, cb)); });
    tbl.append(row);
  });
  box.append(el('section', {class:'sec'}, el('h2', {}, 'What TiTia can use, and where'), el('p', {class:'lead'}, 'Give each place only what it needs. Anyone who gets an API key can use what is ticked under “API keys”, so it starts small.'), el('div', {class:'card', style:'overflow:auto'}, tbl)));

  // behaviour
  const d = S.delegation, c = S.compression, num2 = (v, ph) => input('number', v, ph);
  const f = {steps:num2(S.agent.max_steps||'', 'default 90'), term:num2(S.terminal.timeout), kids:num2(d.max_concurrent_children), iters:num2(d.max_iterations), keep:num2(c.keep_last), thr:num2(c.threshold)};
  const comp = swtch(c.enabled, v => save({compression:{enabled:v}}), 'Summarise long chats');
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Limits'), el('div', {class:'card'},
    el('div', {class:'grid2'}, fld('Steps per turn', f.steps, 'How many tool calls TiTia may chain for one message.'), fld('Terminal command time limit (seconds)', f.term)),
    el('div', {class:'grid2'}, fld('Helper agents at once', f.kids, 'Up to 8.'), fld('Steps per helper', f.iters)),
    el('div', {class:'swrow'}, el('div', {}, el('b', {}, 'Summarise long chats'), el('span', {class:'d'}, 'When a chat grows past the share below of the model\u2019s window, older messages become a summary. Nothing is deleted; search still finds it.')), comp),
    el('div', {class:'grid2', style:'margin-top:10px'}, fld('Summarise at (share of window, 0.2 to 0.9)', f.thr), fld('Keep the last this many messages exactly', f.keep)),
    el('button', {class:'btn', on:{click:e=>act(e.target, ()=>save({agent:{max_steps:parseInt(f.steps.value)||0}, terminal:{timeout:parseInt(f.term.value)||60}, delegation:{max_concurrent_children:parseInt(f.kids.value)||3, max_iterations:parseInt(f.iters.value)||30}, compression:{threshold:parseFloat(f.thr.value)||0.5, keep_last:parseInt(f.keep.value)||8}}))}}, 'Save limits'))));

  // MCP
  const sec = el('section', {class:'sec'}, el('h2', {}, 'MCP servers'), el('p', {class:'lead'}, 'MCP lets TiTia use outside tools: GitHub, a database, your files, a browser. Each server\u2019s tools appear as mcp_<server>_<tool>. Only the settings you list here are passed to a server, never your model keys.'));
  const {servers, config: cfg} = await api('/api/mcp');
  if(!servers.length) sec.append(el('div', {class:'empty2'}, el('b', {}, 'No MCP servers'), 'Add one below, for example the command npx with the arguments -y @modelcontextprotocol/server-filesystem /path.'));
  servers.forEach(s => sec.append(el('div', {class:'card'}, el('div', {class:'top'}, el('div', {}, el('h3', {}, s.name, el('small', {}, s.kind+' server')),
    el('p', {}, s.connected ? s.tools+' tool(s) ready' : (s.enabled ? (s.error||'Not connected') : 'Switched off')), s.connected ? null : null),
    el('div', {class:'btns'}, el('span', {class:'pill '+(s.connected?'ok':(s.enabled?'bad':''))}, s.connected?'Connected':(s.enabled?'Failed':'Off')),
      swtch(s.enabled, async v => { const n = {...cfg}; n[s.name] = {...n[s.name], enabled:v}; await api('/api/config', {method:'PUT', ...jbody({mcp_servers:n})}); setTimeout(()=>PAGES.tools.load(), 1200); }, 'Enable '+s.name),
      el('button', {class:'btn danger sm', on:{click:()=>ask('Remove '+s.name+'?', 'TiTia stops using its tools.', 'Remove', async()=>{ const n = {...cfg}; delete n[s.name]; await api('/api/config', {method:'PUT', ...jbody({mcp_servers:n})}); setTimeout(()=>PAGES.tools.load(), 600); })}}, 'Remove'))))));
  const nm = input('text', '', 'name, e.g. files'), cmd = input('text', '', 'npx'), args = input('text', '', '-y @modelcontextprotocol/server-filesystem /home/me/docs'), url = input('text', '', 'https://example.com/mcp  (instead of a command)');
  sec.append(el('div', {class:'card', style:'border-style:dashed'}, el('h3', {}, 'Add an MCP server'), el('div', {style:'height:12px'}),
    el('div', {class:'grid3'}, fld('Name', nm), fld('Command', cmd), fld('Arguments', args)), fld('Or a web address', url),
    el('div', {class:'btns'}, el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const name = nm.value.trim(); if(!name) throw new Error('Give it a name');
      const entry = url.value.trim() ? {url:url.value.trim()} : {command:cmd.value.trim(), args:args.value.trim() ? args.value.trim().split(/\s+/) : []};
      await api('/api/config', {method:'PUT', ...jbody({mcp_servers:{...cfg, [name]:entry}})}); setTimeout(()=>PAGES.tools.load(), 2500); }, 'Added. Connecting\u2026')}}, 'Add server'),
      el('button', {class:'btn ghost', on:{click:e=>act(e.target, async()=>{ await api('/api/mcp/reload', {method:'POST', ...jbody({})}); PAGES.tools.load(); }, 'Reconnected')}}, 'Reconnect all'))));
  box.append(sec);
}};

PAGES.scheduler = {async load(){
  const box = page('scheduler', 'Scheduler', 'Tell TiTia once, and it does the job on a schedule: a morning summary, a weekly report, a reminder.', true);
  const {jobs, timezone, enabled} = await api('/api/jobs');
  const reload = () => PAGES.scheduler.load();
  const sec = el('section', {class:'sec'}, el('h2', {}, 'Jobs'));
  sec.append(el('div', {class:'swrow', style:'border:0'}, el('div', {}, el('b', {}, 'Run jobs automatically'), el('span', {class:'d'}, 'Checks every 30 seconds. Switch off to pause everything.')), swtch(enabled, v => api('/api/config', {method:'PUT', ...jbody({cron:{enabled:v}})}), 'Run jobs')));
  if(!jobs.length) sec.append(el('div', {class:'empty2'}, el('b', {}, 'No jobs yet'), 'Create one below, or ask in a chat: \u201cevery weekday at 8 send me a summary of my notes on Telegram\u201d.'));
  jobs.forEach(j => {
    const out = el('div');
    sec.append(el('article', {class:'card'}, el('div', {class:'top'}, el('div', {}, el('h3', {}, j.name, el('small', {}, j.schedule+' \u00b7 sends to '+j.deliver)),
      el('p', {}, j.enabled ? (j.next_run ? 'Next run '+inn(j.next_run) : 'Finished') : 'Paused', ' \u00b7 last run '+ago(j.last_run)+(j.last_status ? ' ('+j.last_status+')' : ''))),
      swtch(j.enabled, async v => { await api('/api/jobs/'+j.id, {method:'PATCH', ...jbody({enabled:v})}); reload(); }, 'Enable '+j.name)),
      el('p', {class:'mono', style:'margin-top:10px;white-space:pre-wrap'}, j.prompt),
      el('div', {class:'btns', style:'margin-top:10px'}, el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ await api('/api/jobs/'+j.id+'/run', {method:'POST', ...jbody({})}); setTimeout(reload, 4000); }, 'Started. Refreshing in a moment.')}}, 'Run now'),
        el('button', {class:'btn ghost sm', on:{click:async()=>{ if(out.firstChild){ out.innerHTML=''; return; } const r = await api('/api/jobs/'+j.id+'/output'); out.append(r.runs.length ? r.runs.map(x => el('pre', {}, x.text)) : el('p', {}, 'No output yet.')); }}}, 'Last results'),
        el('button', {class:'btn danger sm', on:{click:()=>ask('Delete '+j.name+'?', 'It will not run again.', 'Delete', async()=>{ await api('/api/jobs/'+j.id, {method:'DELETE'}); reload(); })}}, 'Delete')), out));
  });
  const name = input('text', '', 'Morning summary'), prompt = el('textarea', {rows:4, placeholder:'What should TiTia do each time? Include everything it needs: it starts with no memory of this chat.'}), sch = input('text', '', 'every 1h');
  const dl = input('text', '', 'local');
  const presets = [['Every hour','every 1h'],['Daily 8:00','0 8 * * *'],['Weekdays 9:00','0 9 * * 1-5'],['In 30 minutes','30m']];
  sec.append(el('div', {class:'card', style:'border-style:dashed'}, el('h3', {}, 'New job'), el('div', {style:'height:12px'}), fld('Name', name), fld('What to do', prompt),
    fld('When', sch, 'Examples: 30m (once) \u00b7 every 2h \u00b7 0 8 * * 1-5 (cron: minute hour day month weekday) \u00b7 2027-01-01T09:00'),
    el('div', {class:'btns', style:'margin:-4px 0 14px'}, presets.map(([t, v]) => el('button', {class:'btn ghost sm', type:'button', on:{click:()=>{ sch.value = v; }}}, t))),
    fld('Send the result to', dl, 'local = only save it here \u00b7 telegram:CHAT_ID \u00b7 whatsapp:PHONE'),
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await api('/api/jobs', {method:'POST', ...jbody({name:name.value, prompt:prompt.value, schedule:sch.value, deliver:dl.value||'local'})}); reload(); }, 'Job created')}}, 'Create job')));
  const tz = input('text', timezone, 'Europe/London');
  sec.append(el('div', {class:'card flat'}, el('div', {class:'grid2', style:'align-items:end'}, fld('Time zone for cron schedules', tz, 'Example: Asia/Dhaka'),
    el('div', {class:'fld'}, el('div', {class:'btns'}, el('button', {class:'btn ghost sm', on:{click:()=>{ tz.value = Intl.DateTimeFormat().resolvedOptions().timeZone; }}}, 'Use this device'), el('button', {class:'btn sm', on:{click:e=>act(e.target, async()=>{ await api('/api/config', {method:'PUT', ...jbody({scheduler:{timezone:tz.value.trim()||'UTC'}})}); }, 'Saved')}}, 'Save'))))));
  box.append(sec);
}};

PAGES.channels = {async load(){
  const box = page('channels', 'Channels', 'Talk to TiTia from Telegram or WhatsApp. Strangers get a one-time code that you approve here.', true);
  const [st, {secrets}, {settings}] = await Promise.all([api('/api/channels'), api('/api/secrets'), api('/api/config')]);
  const reload = () => PAGES.channels.load();
  const sec = n => secrets.find(s => s.name===n) || {};
  const put = (name, value) => api('/api/secrets', {method:'PUT', ...jbody({name, value})});
  const secretField = (name, label, hint) => { const s = sec(name), i = input('password', '', s.set ? 'Saved: '+s.preview+(s.source==='environment' ? ' (from environment)' : '') : 'Not set');
    return el('div', {class:'fld'}, el('label', {}, label), el('div', {class:'btns', style:'flex-wrap:nowrap'}, i, el('button', {class:'btn sm', on:{click:e=>act(e.target, async()=>{ if(!i.value.trim()) throw new Error('Paste a value first'); await put(name, i.value.trim()); reload(); }, 'Saved')}}, 'Save'), s.set && s.source!=='environment' ? el('button', {class:'btn danger sm', on:{click:()=>act(null, async()=>{ await put(name, ''); reload(); })}}, 'Clear') : null), hint ? el('small', {}, hint) : null); };
  const idsBox = (plat, cur) => { const t = el('textarea', {rows:2, spellcheck:'false', placeholder:'user IDs, one per line'}); t.value = (settings.channels[plat].allowed||[]).join('\n'); return [t, () => api('/api/config', {method:'PUT', ...jbody({channels:{[plat]:{allowed:t.value.split(/[\s,]+/).filter(Boolean)}}})})]; };

  const T = st.telegram, tw = idsBox('telegram'), tcard = el('article', {class:'card'}, el('div', {class:'top'}, el('div', {}, el('h3', {}, 'Telegram', el('small', {}, T.running ? 'running ('+T.mode+')' : 'not running')), el('p', {}, 'Create a bot with @BotFather in Telegram, then paste its token here. Works without a public address.')),
    swtch(T.enabled, async v => { await api('/api/config', {method:'PUT', ...jbody({channels:{telegram:{enabled:v}}})}); setTimeout(reload, 800); }, 'Enable Telegram')),
    el('div', {style:'height:12px'}), secretField('TELEGRAM_BOT_TOKEN', 'Bot token'),
    el('div', {class:'swrow'}, el('div', {}, el('b', {}, 'Approve strangers with a code'), el('span', {class:'d'}, 'Off = anyone not on the list below is ignored silently.')), swtch(T.pairing, v => api('/api/config', {method:'PUT', ...jbody({channels:{telegram:{pairing:v}}})}), 'Pairing')),
    fld('Always allowed Telegram user IDs', tw[0], 'Optional. Find an ID by messaging the bot: the pairing message shows it in Pending below.'), el('button', {class:'btn sm', on:{click:e=>act(e.target, tw[1], 'Saved')}}, 'Save list'));
  const W = st.whatsapp, ww = idsBox('whatsapp'), pid = input('text', W.phone_number_id, 'Phone number ID from Meta');
  const hook = location.origin+W.webhook_path;
  const wcard = el('article', {class:'card'}, el('div', {class:'top'}, el('div', {}, el('h3', {}, 'WhatsApp', el('small', {}, W.running ? 'running' : 'not running')), el('p', {}, 'Uses Meta\u2019s WhatsApp Cloud API. It needs a public https address, because Meta sends messages to it.')),
    swtch(W.enabled, async v => { await api('/api/config', {method:'PUT', ...jbody({channels:{whatsapp:{enabled:v}}})}); setTimeout(reload, 800); }, 'Enable WhatsApp')),
    el('div', {style:'height:12px'}), el('div', {class:'fld'}, el('span', {class:'l'}, 'Webhook address to paste into Meta'), el('div', {class:'btns', style:'flex-wrap:nowrap'}, el('span', {class:'mono', style:'flex:1;overflow-wrap:anywhere'}, hook), el('button', {class:'btn ghost sm', on:{click:()=>copy(hook)}}, 'Copy')),
      el('small', {}, location.protocol==='https:' ? 'Meta also asks for the verify token below.' : 'This page is not on https. Put TiTia behind an https address first (a tunnel or a reverse proxy).')),
    fld('Phone number ID', pid), el('button', {class:'btn sm', style:'margin:-4px 0 14px', on:{click:e=>act(e.target, ()=>api('/api/config', {method:'PUT', ...jbody({channels:{whatsapp:{phone_number_id:pid.value.trim()}}})}), 'Saved')}}, 'Save ID'),
    secretField('WHATSAPP_TOKEN', 'Access token'), secretField('WHATSAPP_VERIFY_TOKEN', 'Verify token', 'Any text you choose. Type the same text in Meta.'), secretField('WHATSAPP_APP_SECRET', 'App secret', 'Required. TiTia rejects every message that is not signed with it.'),
    el('div', {class:'swrow'}, el('div', {}, el('b', {}, 'Approve strangers with a code'), el('span', {class:'d'}, 'Off = anyone not on the list below is ignored silently.')), swtch(W.pairing, v => api('/api/config', {method:'PUT', ...jbody({channels:{whatsapp:{pairing:v}}})}), 'Pairing')),
    fld('Always allowed phone numbers', ww[0], 'Digits with country code, no plus sign, e.g. 8801700000000.'), el('button', {class:'btn sm', on:{click:e=>act(e.target, ww[1], 'Saved')}}, 'Save list'));
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Apps'), tcard, wcard));

  const pend = st.pairing.pending, appr = st.pairing.approved, pc = el('section', {class:'sec'}, el('h2', {}, 'People'), el('p', {class:'lead'}, 'When someone new messages the bot, they get an 8-letter code. Approve it only if you know who it is.'));
  pc.append(el('h3', {style:'font:700 16px var(--serif);margin:0 0 6px'}, 'Waiting for approval'));
  if(!pend.length) pc.append(el('p', {class:'muted'}, 'Nobody is waiting.'));
  pend.forEach(p => pc.append(el('div', {class:'keyrow'}, el('span', {class:'l'}, p.platform), el('span', {class:'mono'}, p.code+'   '+(p.name||'')+'  (id '+p.user+')'), el('span', {class:'muted', style:'font-size:12.5px'}, p.minutes_left+' min left'),
    el('button', {class:'btn sm', on:{click:()=>act(null, async()=>{ await api('/api/pairing/approve', {method:'POST', ...jbody({platform:p.platform, code:p.code})}); reload(); }, 'Approved')}}, 'Approve'),
    el('button', {class:'btn danger sm', on:{click:()=>act(null, async()=>{ await api('/api/pairing/deny', {method:'POST', ...jbody({platform:p.platform, code:p.code})}); reload(); })}}, 'Deny'))));
  const manual = input('text', '', 'Code from the person, e.g. K7M2QX9P'), mp = select([['telegram','Telegram'],['whatsapp','WhatsApp']]);
  pc.append(el('div', {class:'grid3', style:'margin-top:10px;align-items:end'}, fld('Channel', mp), fld('Enter a code', manual), el('div', {class:'fld'}, el('button', {class:'btn sm', on:{click:e=>act(e.target, async()=>{ await api('/api/pairing/approve', {method:'POST', ...jbody({platform:mp.value, code:manual.value})}); reload(); }, 'Approved')}}, 'Approve code'))));
  pc.append(el('h3', {style:'font:700 16px var(--serif);margin:22px 0 6px'}, 'Approved'));
  if(!appr.length) pc.append(el('p', {class:'muted'}, 'No approved people yet (the allowed lists above are separate).'));
  appr.forEach(p => pc.append(el('div', {class:'keyrow'}, el('span', {class:'l'}, p.platform), el('span', {class:'mono'}, (p.name||'')+'  (id '+p.user+')'), el('button', {class:'btn danger sm', on:{click:()=>ask('Remove access?', 'They get a new code if they message again.', 'Remove access', async()=>{ await api('/api/pairing/revoke', {method:'POST', ...jbody({platform:p.platform, user:p.user})}); reload(); })}}, 'Remove'))));
  box.append(pc);
}};
