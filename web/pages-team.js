/* Skills (with the curator), Knowledge, Team (profiles) and Board pages. */
const jget = (p) => api(p);
const jsend = (p, method, body) => api(p, {method, ...(body===undefined ? {} : jbody(body))});
const rowOf = (...kids) => el('div', {class:'rowx'}, ...kids);

// ------------------------------------------------------------------ Skills
PAGES.skills = {async load(){
  const box = page('skills', 'Skills', 'Routines TiTia saved after you showed it a task. It loads the right one when a similar task comes up. The curator keeps the pile tidy.', true);
  const d = await jget('/api/skills'), reload = () => PAGES.skills.load();
  const c = d.config;
  const stateOf = {active:'ok', stale:'warn'};
  const sec = el('section', {class:'sec'}, el('h2', {}, d.skills.length ? d.skills.length+' skill'+(d.skills.length===1?'':'s') : 'No skills yet'));
  if(!d.skills.length) sec.append(el('div', {class:'empty2'}, el('b', {}, 'Nothing saved yet'), 'Say “Teach skill weekly-report: …” in a chat, or write one below.'));
  d.skills.forEach(s => sec.append(el('div', {class:'card'},
    el('div', {class:'top'}, el('div', {},
      el('h3', {}, s.name, el('span', {class:'pill '+(stateOf[s.state]||'')}, s.state), s.pinned ? el('span', {class:'pill'}, 'pinned') : null, s.agent_created ? el('small', {}, 'made by TiTia') : el('small', {}, 'made by you')),
      el('p', {}, s.description || 'No description'),
      el('p', {class:'meta'}, 'used '+s.uses+'× · viewed '+s.views+'× · improved '+s.patches+'× · idle '+Math.round(s.idle_days)+' days'+(s.due ? ' · '+s.due : ''))),
    el('div', {class:'btns'},
      el('button', {class:'btn ghost sm', on:{click:()=>editSkill(s.name, reload)}}, 'Edit'),
      el('button', {class:'btn ghost sm', title:'A pinned skill is never archived by the curator', on:{click:()=>act(null, async()=>{ await jsend('/api/skills/'+s.name+'/pin', 'POST', {pinned:!s.pinned}); reload(); })}}, s.pinned?'Unpin':'Pin'),
      el('button', {class:'btn ghost sm', on:{click:()=>act(null, async()=>{ await jsend('/api/skills/'+s.name+'/archive', 'POST', {}); reload(); }, 'Archived. You can bring it back below.')}}, 'Archive'),
      el('button', {class:'btn danger sm', on:{click:()=>ask('Delete “'+s.name+'”?', 'It moves to a trash folder inside your data.', 'Delete', async()=>{ await api('/v1/skills/'+s.name, {method:'DELETE'}); reload(); })}}, 'Delete'))))));
  sec.append(el('button', {class:'btn', on:{click:()=>newSkill(reload)}}, 'Write a skill'));
  box.append(sec);
  if(d.archived.length){
    const a = el('section', {class:'sec'}, el('h2', {}, 'Archived'), el('p', {class:'lead'}, 'Not loaded in chats. Nothing is lost.'));
    d.archived.forEach(s => a.append(el('div', {class:'keyrow'}, el('span', {class:'l'}, s.name || s), el('span', {class:'mono', style:'flex:1'}, ''), el('button', {class:'btn ghost sm', on:{click:()=>act(null, async()=>{ await jsend('/api/skills/'+(s.name||s)+'/restore', 'POST', {}); reload(); }, 'Restored')}}, 'Restore'))));
    box.append(a);
  }
  const cur = el('section', {class:'sec'}, el('h2', {}, 'Curator'), el('p', {class:'lead'}, 'Every '+Math.round(c.interval_hours/24)+' days, while you are away, it marks skills nobody uses as stale ('+c.stale_after_days+' days) and archives them ('+c.archive_after_days+' days). It never touches skills you pinned or wrote yourself. A backup is taken before every change.'));
  const rep = d.last_report;
  cur.append(el('div', {class:'card'}, el('p', {style:'margin:0'}, d.last_run ? 'Last run '+ago(d.last_run)+(rep ? ': checked '+rep.checked+', '+(rep.stale||[]).length+' marked stale, '+(rep.archived||[]).length+' archived'+((rep.merged||[]).length ? ', '+rep.merged.length+' merged' : '')+(rep.dry_run ? ' (preview only)' : '') : '') : 'It has not run yet.'),
    el('div', {class:'btns', style:'margin-top:12px'},
      el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/curator/run', 'POST', {dry_run:true}); modal('What the curator would do', el('pre', {class:'code'}, JSON.stringify(r, null, 1).slice(0, 2500)), close => [el('button', {class:'btn', on:{click:close}}, 'Close')]); })}}, 'Preview a run'),
      el('button', {class:'btn sm', on:{click:e=>act(e.target, async()=>{ await jsend('/api/curator/run', 'POST', {}); reload(); }, 'Curator finished')}}, 'Run now'),
      el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ await jsend('/api/curator/backup', 'POST', {}); reload(); }, 'Backup saved')}}, 'Back up skills'))));
  if(d.backups.length) cur.append(el('p', {class:'muted', style:'font-size:13px'}, 'Backups: '+d.backups.slice(0,5).map(b => b.name||b).join(', ')));
  box.append(cur);
}};
async function editSkill(name, reload){
  const sk = await api('/v1/skills/'+name);
  const ta = el('textarea', {rows:'14', spellcheck:'false'}); ta.value = sk.content || sk.text || '';
  modal('Edit '+name, fld('SKILL.md', ta, 'The first lines (between ---) hold the name and a one-line description.'), close => [
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/skills/'+name, 'PUT', {content:ta.value}); close(); reload(); }, 'Saved')}}, 'Save'), el('button', {class:'btn ghost', on:{click:close}}, 'Cancel')]);
}
function newSkill(reload){
  const n = input('text', '', 'weekly-report'), ta = el('textarea', {rows:'10', spellcheck:'false'}); ta.value = '---\nname: weekly-report\ndescription: One line about when to use this\n---\n1. First step\n2. Second step\n';
  modal('Write a skill', el('div', {}, fld('Name', n, 'Lowercase letters, digits and - only.'), fld('Content', ta)), close => [
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/skills', 'POST', {name:n.value.trim(), content:ta.value}); close(); reload(); }, 'Skill saved')}}, 'Save'), el('button', {class:'btn ghost', on:{click:close}}, 'Cancel')]);
}

// ------------------------------------------------------------------ Knowledge
PAGES.knowledge = {async load(){
  const box = page('knowledge', 'Knowledge', 'Your own documents: manuals, price lists, notes. TiTia searches them when a question needs them and names the document. Nothing is sent away to be indexed.', true);
  const [{documents}, {projects}] = await Promise.all([jget('/api/knowledge'), jget('/api/projects')]), reload = () => PAGES.knowledge.load();
  const projOpts = [['', 'Shared'], ...projects.map(p => [p.name, p.name])];
  const sec = el('section', {class:'sec'}, el('h2', {}, documents.length ? documents.length+' document'+(documents.length===1?'':'s') : 'No documents yet'));
  if(!documents.length) sec.append(el('div', {class:'empty2'}, el('b', {}, 'Add your first document'), 'Text, Markdown, CSV, JSON or HTML files, or paste text. PDF and Word files are not read: paste their text instead.'));
  documents.forEach(d => sec.append(el('div', {class:'keyrow'}, el('span', {class:'l', style:'flex:1;font-weight:600'}, d.name), d.flagged ? el('span', {class:'pill warn', title:'This document contains text that tries to instruct an AI. TiTia treats it as data and leaves those passages out.'}, 'contains instructions') : null,
    el('span', {class:'muted', style:'font-size:12.5px'}, num(d.size)+' chars · '+d.chunks+' parts · '+ago(d.added)),
    (() => { const s = select(projOpts, d.project||''); s.setAttribute('aria-label', 'Project for '+d.name); s.style.maxWidth = '170px'; s.onchange = async () => { try{ await jsend('/api/knowledge/'+d.id+'/project', 'PUT', {project:s.value}); toast(s.value ? 'Moved to '+s.value : 'Now shared'); }catch(e){ toast(e.message, true); reload(); } }; return s; })(),
    el('button', {class:'btn ghost sm', on:{click:async()=>{ const r = await jget('/api/knowledge/'+d.id); modal(d.name, el('pre', {class:'code', style:'max-height:50vh;overflow:auto;white-space:pre-wrap'}, r.text+(r.truncated?'\n\n…':'')), close => [el('button', {class:'btn', on:{click:close}}, 'Close')]); }}}, 'Read'),
    el('button', {class:'btn danger sm', on:{click:()=>ask('Remove “'+d.name+'”?', 'TiTia stops finding it.', 'Remove', async()=>{ await api('/api/knowledge/'+d.id, {method:'DELETE'}); reload(); })}}, 'Remove'))));
  box.append(sec);
  const psec = el('section', {class:'sec'}, el('h2', {}, 'Projects'), el('p', {class:'lead'}, 'A project keeps one piece of work apart: its own notes for TiTia and its own documents. In a chat, send /project name and TiTia reads those notes and searches those documents (plus the shared ones). Other chats never see them.'));
  if(!projects.length) psec.append(el('div', {class:'empty2'}, el('b', {}, 'No projects yet'), 'Add one for a client, a shop or a trip.'));
  projects.forEach(p => psec.append(el('div', {class:'keyrow'}, el('span', {class:'l', style:'flex:1;font-weight:600'}, p.name), el('span', {class:'muted', style:'font-size:12.5px'}, p.docs+' document'+(p.docs===1?'':'s')),
    el('button', {class:'btn ghost sm', on:{click:()=>editProject(p, reload)}}, 'Edit'),
    el('button', {class:'btn danger sm', on:{click:()=>ask('Remove project '+p.name+'?', 'Its documents are kept and become shared with every chat.', 'Remove', async()=>{ await api('/api/projects/'+p.name, {method:'DELETE'}); reload(); })}}, 'Remove'))));
  psec.append(el('button', {class:'btn', on:{click:()=>editProject(null, reload)}}, 'Add a project'));
  box.append(psec);
  const name = input('text', '', 'Refund policy'), proj = select(projOpts, ''), ta = el('textarea', {rows:'6', placeholder:'Paste text here'}), file = el('input', {type:'file', accept:'.txt,.md,.markdown,.csv,.json,.html,.htm,.log,text/*', 'aria-label':'Choose a text file'});
  file.onchange = async () => { const f = file.files[0]; if(!f) return; if(f.size > 1900000){ toast('That file is larger than 1.9 MB', true); file.value=''; return; } ta.value = await f.text(); if(!name.value) name.value = f.name; };
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Add a document'), el('div', {class:'card'}, fld('Name', name, 'Adding a document with the same name replaces the old one.'), projects.length ? fld('Who can find it', proj, 'Shared: every chat. A project: only chats that use it (and shared ones are still found).') : null, fld('Text', ta), fld('Or choose a file', file),
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/knowledge', 'POST', {name:name.value, text:ta.value, project:proj.value}); toast('Added in '+r.document.chunks+' parts'); reload(); })}}, 'Add'))));
  const q = input('text', '', 'Ask your documents something'), out = el('div');
  const go = () => act(null, async()=>{ const r = await jget('/api/knowledge-search?q='+encodeURIComponent(q.value)); out.innerHTML = ''; if(!r.results.length) out.append(el('p', {class:'muted'}, 'Nothing found.')); r.results.forEach(h => out.append(el('div', {class:'card flat hit'}, el('b', {}, h.doc+' · part '+h.part), el('p', {}, h.text.slice(0, 420)+(h.text.length>420?'…':''))))); });
  q.addEventListener('keydown', e => { if(e.key==='Enter') go(); });
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Try a search'), rowOf(q, el('button', {class:'btn ghost', on:{click:go}}, 'Search')), out));
}};

function editProject(p, reload){
  const nm = input('text', p ? p.name : '', 'acme-shop'), ins = el('textarea', {rows:'7', placeholder:'Who this is for, what matters, words to avoid, where things live.'}); ins.value = p ? p.instructions : '';
  if(p) nm.disabled = true;
  modal(p ? 'Edit '+p.name : 'Add a project', el('div', {}, fld('Name', nm, 'Lowercase letters, digits and hyphens.'), fld('Notes for TiTia', ins, 'Background and wishes in your own words. Up to 4,000 characters.')),
    close => [el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/projects/'+nm.value.trim().toLowerCase(), 'PUT', {instructions:ins.value}); close(); reload(); }, 'Saved')}}, 'Save'), el('button', {class:'btn ghost', on:{click:close}}, 'Cancel')]);
}

// ------------------------------------------------------------------ Team
PAGES.team = {async load(){
  const box = page('team', 'Team', 'Each profile is its own agent with its own memory, tools and budget. Give them cards on the Board, or ask one directly.', true);
  const d = await jget('/api/profiles'), reload = () => PAGES.team.load();
  if(!d.profiles.length) box.append(el('div', {class:'empty2'}, el('b', {}, 'You work alone so far'), 'Add a researcher, a writer or a coder. They keep their own notes and only get the tools you allow.'));
  const chartNode = (n, depth) => el('li', {}, el('span', {class:'dotc', style:'background:'+(n.color||'var(--accent)')}), el('b', {}, n.title), ' ', el('span', {class:'muted'}, n.name), n.reports.length ? el('ul', {}, n.reports.map(r => chartNode(r, depth+1))) : null);
  if(d.profiles.length) box.append(el('section', {class:'sec'}, el('h2', {}, 'Who reports to whom'), el('ul', {class:'org'}, el('li', {}, el('span', {class:'dotc', style:'background:var(--ink)'}), el('b', {}, 'You'), el('ul', {}, d.chart.you.map(n => chartNode(n, 1)))))));
  const sec = el('section', {class:'sec'}, el('h2', {}, 'Profiles'));
  d.profiles.forEach(p => {
    const cap = p.monthly_tokens;
    sec.append(el('div', {class:'card'}, el('div', {class:'top'}, el('div', {},
        el('h3', {}, el('span', {class:'dotc', style:'background:'+p.color}), p.title, el('small', {}, p.name), p.reports_to ? el('small', {}, 'reports to '+p.reports_to) : null),
        el('p', {}, p.role || 'No role written yet'),
        el('p', {class:'meta'}, 'Tools: '+p.toolsets.join(', ')), el('p', {class:'meta'}, 'This month: '+num(p.used_tokens)+' tokens'+(cap ? ' of '+num(cap) : ' (no limit)')+(p.model && p.model.model ? ' · own model '+p.model.model : ''))),
      el('div', {class:'btns'}, el('button', {class:'btn sm', on:{click:()=>askProfile(p)}}, 'Ask'), el('button', {class:'btn ghost sm', on:{click:()=>editProfile(p, d, reload)}}, 'Edit'),
        el('button', {class:'btn danger sm', on:{click:()=>ask('Remove '+p.title+'?', 'Its notes and chats move to a trash folder. Cards assigned to it stay on the board.', 'Remove', async()=>{ await api('/api/profiles/'+p.name, {method:'DELETE'}); reload(); })}}, 'Remove')))));
  });
  sec.append(el('button', {class:'btn', on:{click:()=>editProfile(null, d, reload)}}, 'Add a profile'));
  box.append(sec);
}};
function askProfile(p){
  const ta = el('textarea', {rows:'4', placeholder:'What should '+p.title+' do?'}), out = el('div', {class:'answer'}); let sid = null;
  modal('Ask '+p.title, el('div', {}, ta, out), close => [el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ e.target.textContent = 'Working...'; out.textContent = ''; const r = await jsend('/api/profiles/'+p.name+'/ask', 'POST', {message:ta.value, session_id:sid}); sid = r.session_id; out.append(el('div', {class:'m assistant titia', html:md(r.answer)})); ta.value=''; })}}, 'Send'), el('button', {class:'btn ghost', on:{click:close}}, 'Close')]);
}
async function editProfile(p, d, reload){
  const isNew = !p, cur = isNew ? {} : p;
  const name = input('text', cur.name||'', 'researcher'), title = input('text', cur.title||'', 'Researcher'), role = input('text', cur.role||'', 'Finds sources and checks facts'), color = input('text', cur.color||'#4aa3a0');
  const tpl = select([['', 'Blank'], ...Object.entries(d.templates).map(([k, v]) => [k, v.title])], '');
  const soul = el('textarea', {rows:'5', placeholder:'How this agent thinks and writes'}); const budget = input('number', cur.monthly_tokens||0);
  const boss = select([['', 'You'], ...d.profiles.filter(x => !p || x.name!==p.name).map(x => [x.name, x.title])], cur.reports_to||'');
  const tools = el('div', {class:'chips'}); const on = new Set(cur.toolsets || ['web','file','memory','skills','history','todo']);
  const chips = () => { tools.innerHTML = ''; d.toolsets.forEach(t => tools.append(el('button', {type:'button', class:'chip'+(on.has(t)?' on':''), 'aria-pressed':String(on.has(t)), on:{click:()=>{ on.has(t) ? on.delete(t) : on.add(t); chips(); }}}, t))); }; chips();
  if(!isNew){ soul.value = (await jget('/api/profiles/'+p.name)).soul; name.disabled = true; }
  tpl.onchange = () => { const t = d.templates[tpl.value]; if(!t) return; title.value = t.title; soul.value = t.soul; on.clear(); t.toolsets.forEach(x => on.add(x)); chips(); if(!name.value) name.value = tpl.value; };
  const body = el('div', {}, isNew ? fld('Start from', tpl) : null, el('div', {class:'grid2'}, fld('Short name', name, isNew ? 'Lowercase, no spaces. Cannot change later.' : ''), fld('Title', title)), fld('Role', role), fld('Personality', soul, 'Saved as this profile’s SOUL.md.'),
    fld('Tools it may use', tools, 'Turn off “terminal” and “code” for an agent that should only read and write.'), el('div', {class:'grid2'}, fld('Reports to', boss), fld('Monthly token limit', budget, '0 means no limit.')), fld('Colour', color));
  modal(isNew ? 'Add a profile' : 'Edit '+p.title, body, close => [el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{
    const b = {title:title.value, role:role.value, color:color.value, toolsets:[...on], monthly_tokens:Number(budget.value||0), reports_to:boss.value, soul:soul.value};
    if(isNew){ b.name = name.value; if(tpl.value) b.template = tpl.value; await jsend('/api/profiles', 'POST', b); } else await jsend('/api/profiles/'+p.name, 'PUT', b);
    close(); reload(); }, 'Saved')}}, 'Save'), el('button', {class:'btn ghost', on:{click:close}}, 'Cancel')]);
}

// ------------------------------------------------------------------ Board
PAGES.board = {timer:null, async load(){
  clearInterval(this.timer);
  const box = page('board', 'Board', 'Cards move left to right by themselves. Give a card to a profile and it gets worked on. Blocked and Review cards are waiting for you.', true);
  const d = await jget('/api/board'), reload = () => PAGES.board.load(), self = this;
  const st = d.stats;
  box.append(el('div', {class:'btns', style:'margin:0 0 18px'}, el('button', {class:'btn', on:{click:()=>newCard(d, reload)}}, 'New card'),
    el('button', {class:'btn ghost', on:{click:e=>act(e.target, async()=>{ const r = await jsend('/api/board-run', 'POST', {}); toast(r.started ? r.started+' card(s) started' : 'Nothing ready to start'); reload(); })}}, 'Run now'),
    el('span', {class:'muted', style:'font-size:13px'}, st.workers+' of '+st.max_workers+' workers busy'+(st.enabled?'':' · board is turned off'))));
  const cols = ['triage','todo','ready','running','blocked','review','done'], names = {triage:'Needs an owner', todo:'Waiting', ready:'Ready', running:'Working', blocked:'Blocked', review:'Review', done:'Done'};
  const prof = Object.fromEntries(d.profiles.map(p => [p.name, p]));
  const grid = el('div', {class:'board'});
  const core = new Set(['ready', 'running', 'done']), hidden = [];
  cols.forEach(c => {
    const cards = d.cards.filter(x => x.status===c);
    if(!cards.length && !core.has(c)){ hidden.push(names[c]); return; }
    const col = el('div', {class:'bcol c-'+c}, el('h3', {}, names[c], el('span', {class:'n'}, cards.length)));
    if(!cards.length) col.append(el('div', {class:'bempty'}, '—'));
    cards.forEach(k => col.append(el('button', {class:'bcard', on:{click:()=>openCard(k.id, d, reload)}}, el('b', {}, k.title), el('span', {class:'who'}, k.assignee ? el('span', {class:'dotc', style:'background:'+((prof[k.assignee]||{}).color||'var(--muted)')}) : null, k.assignee ? (prof[k.assignee]||{title:k.assignee}).title : 'nobody yet', k.parents.length ? ' · after #'+k.parents.join(', #') : '', ' · #'+k.id))));
    grid.append(col);
  });
  box.append(grid);
  if(hidden.length) box.append(el('p', {class:'muted', style:'font-size:13px;margin-top:10px'}, 'Empty, so hidden: '+hidden.join(', ')+'.'));
  if(st.counts.running || st.counts.ready) this.timer = setInterval(() => { if(document.body.dataset.tab==='board') reload(); else clearInterval(self.timer); }, 6000);
}};
function newCard(d, reload){
  const t = input('text', '', 'What needs doing?'), b = el('textarea', {rows:'4', placeholder:'Details: what a good result looks like, where to look'}), a = select([['', 'Nobody yet'], ...d.profiles.map(p => [p.name, p.title])], '');
  const par = input('text', '', 'e.g. 3, 5');
  modal('New card', el('div', {}, fld('Title', t), fld('Details', b), el('div', {class:'grid2'}, fld('Give to', a, 'A card with nobody stays in the first column.'), fld('Starts after cards', par, 'Card numbers, separated by commas. Optional.'))), close => [
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await jsend('/api/board', 'POST', {title:t.value, body:b.value, assignee:a.value, parents:par.value.split(',').map(x=>parseInt(x,10)).filter(x=>x>0)}); close(); reload(); }, 'Card added')}}, 'Add card'), el('button', {class:'btn ghost', on:{click:close}}, 'Cancel')]);
}
async function openCard(id, d, reload){
  const {card:k} = await jget('/api/board/'+id);
  const a = select([['', 'Nobody yet'], ...d.profiles.map(p => [p.name, p.title])], k.assignee||''), s = select(d.columns.filter(x => x!=='running').map(x => [x, x]), k.status);
  const log = el('div', {class:'thread'}, k.comments.map(c => el('div', {class:'cm'}, el('b', {}, c.author), ' ', el('span', {class:'muted'}, ago(c.ts)), el('p', {}, c.body))));
  const say = input('text', '', 'Add a comment'), res = k.result ? el('div', {class:'card flat'}, el('b', {}, 'Result'), el('p', {style:'white-space:pre-wrap'}, k.result)) : null;
  modal('#'+k.id+' '+k.title, el('div', {}, k.body ? el('p', {style:'white-space:pre-wrap'}, k.body) : null, res, el('div', {class:'grid2'}, fld('Given to', a), fld('Column', s)), log, say), close => [
    el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ if(say.value.trim()) await jsend('/api/board/'+k.id+'/comment', 'POST', {text:say.value}); const ch = {}; if(a.value!==(k.assignee||'')) ch.assignee = a.value; if(s.value!==k.status) ch.status = s.value; if(Object.keys(ch).length) await jsend('/api/board/'+k.id, 'PUT', ch); close(); reload(); }, 'Saved')}}, 'Save'),
    el('button', {class:'btn danger', on:{click:()=>ask('Delete card #'+k.id+'?', 'Its comments go too.', 'Delete', async()=>{ await api('/api/board/'+k.id, {method:'DELETE'}); close(); reload(); })}}, 'Delete'), el('button', {class:'btn ghost', on:{click:close}}, 'Close')]);
}
