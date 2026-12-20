/* Models page: add a provider, add API keys, fetch the model list (free ones first), pick the main model and fallbacks. */
PAGES.models = {async load(){
  const box = page('models', 'Models', 'Connect the AI services TiTia thinks with. Add one or more API keys, pick a model, and set backups in case one fails.', true);
  let [{connections}, {settings}, {providers, strategies}] = await Promise.all([api('/api/connections'), api('/api/config'), api('/api/providers')]);
  const byConn = id => connections.find(c => c.id===id);
  const label = c => c ? (c.label || c.provider_name) : '(removed)';
  const reload = () => PAGES.models.load();
  const save = async (patch, msg) => { await api('/api/config', {method:'PUT', ...jbody(patch)}); toast(msg||'Saved'); await reload(); loadStatusDot(); };

  // ---- current model + fallbacks
  const cur = settings.model, chain = [cur.connection && cur.model ? cur : null, ...settings.fallbacks].filter(Boolean);
  const sec1 = el('section', {class:'sec'}, el('h2', {}, 'Main model and backups'),
    el('p', {class:'lead'}, 'TiTia uses the first model. If it fails (rate limit, no credit, outage), it tries the next one, so a chat does not stop.'));
  if(!chain.length){
    sec1.append(el('div', {class:'card'}, el('h3', {}, 'No model chosen yet'), el('p', {}, 'TiTia is in demo mode: it follows simple rules and is not an AI. Add a connection below, fetch its models, and press “Use as main”.')));
  }else{
    const list = el('div', {class:'chain card'});
    chain.forEach((m, i) => {
      const c = byConn(m.connection);
      list.append(el('div', {class:'step'}, el('span', {class:'no'}, i+1),
        el('div', {class:'who'}, el('b', {}, m.model), el('span', {}, label(c)+(i===0?' (main)':' (backup)'))),
        el('div', {class:'btns'},
          el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ const r = await api('/api/connections/'+m.connection+'/test', {method:'POST', ...jbody({model:m.model})}); r.ok ? toast('Works: answered in '+r.ms+' ms') : toast(r.error||'Failed', true); })}}, 'Test'),
          i>0 ? el('button', {class:'btn ghost sm', on:{click:()=>{ const all = chain.slice(); [all[i-1], all[i]] = [all[i], all[i-1]]; save({model:all[0], fallbacks:all.slice(1)}); }}}, 'Move up') : null,
          el('button', {class:'btn danger sm', on:{click:()=>{ const all = chain.filter((_, j) => j!==i); save({model: all[0]||{connection:'', model:''}, fallbacks: all.slice(1)}, 'Removed'); }}}, 'Remove'))));
    });
    sec1.append(list);
  }
  const ctxIn = input('number', cur.context_length||'', 'e.g. 128000');
  sec1.append(el('div', {class:'card flat'}, el('div', {class:'grid2'},
    fld('Context window (tokens)', ctxIn, 'Optional. TiTia summarises old messages when a chat reaches half of this. Empty = 32,000.'),
    el('div', {class:'fld'}, el('span', {class:'l'}, '\u00a0'), el('div', {}, el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, ()=>save({model:{context_length: parseInt(ctxIn.value)||0}}))}}, 'Save context size'))))));
  box.append(sec1);

  // ---- smart choices: cheap model for simple messages, self-check
  const ag = settings.agent || {}, ch = ag.cheap || {};
  const cc = select([['', 'Not used'], ...connections.map(c => [c.id, label(c)])], ch.connection||''), cm = input('text', ch.model||'', 'a small, cheap model id'), cmax = input('number', ag.cheap_max_chars||200);
  const chk = swtch(!!ag.self_check, async v => { await api('/api/config', {method:'PUT', ...jbody({agent:{self_check:v}})}); toast(v ? 'TiTia will check its work after using tools' : 'Self-check is off'); }, 'Check my work');
  box.append(el('section', {class:'sec'}, el('h2', {}, 'Smart choices'),
    el('p', {class:'lead'}, 'Two ways to spend fewer tokens or make fewer mistakes. Both are optional.'),
    el('div', {class:'card'}, el('h3', {}, 'A cheaper model for simple messages'),
      el('p', {}, 'Greetings and short questions go to this model. Anything with code, links, files or tools, and every goal, still goes to the main model. If the cheap model wants a tool, the main model takes over.'),
      el('div', {class:'grid3'}, fld('Connection', cc), fld('Model', cm), fld('Longest message (characters)', cmax)),
      el('div', {class:'btns'}, el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ await api('/api/config', {method:'PUT', ...jbody({agent:{cheap:{connection:cc.value, model:cm.value.trim()}, cheap_max_chars:Number(cmax.value||200)}})}); reload(); }, 'Saved')}}, 'Save'),
        el('button', {class:'btn ghost', on:{click:e=>act(e.target, async()=>{ await api('/api/config', {method:'PUT', ...jbody({agent:{cheap:{connection:'', model:''}}})}); reload(); }, 'Turned off')}}, 'Turn off'))),
    el('div', {class:'card'}, el('div', {class:'swrow'}, el('div', {}, el('b', {}, 'Check my work'), el('span', {class:'d'}, 'After TiTia used tools, it reads its answer against what the tools returned and corrects it if it is wrong. Costs one extra model call per such answer.')), chk))));

  // ---- connections
  const sec2 = el('section', {class:'sec'}, el('h2', {}, 'Connections'), el('p', {class:'lead'}, 'Each connection is one provider with one or more API keys. With several keys, TiTia rotates between them when one is rate-limited or out of credit.'));
  if(!connections.length) sec2.append(el('div', {class:'empty2'}, el('b', {}, 'Nothing connected'), 'Add your first provider below. OpenRouter, Google Gemini and Groq all have free options.'));
  connections.forEach(c => sec2.append(connCard(c)));
  sec2.append(addForm());
  box.append(sec2);

  function connCard(c){
    const card = el('article', {class:'card'});
    const strat = select(strategies.map(s => [s, {fill_first:'Use the first key until it fails', round_robin:'Take turns', least_used:'Least used first', random:'Random'}[s]||s]), c.strategy);
    strat.onchange = () => act(null, async()=>{ await api('/api/connections/'+c.id, {method:'PATCH', ...jbody({strategy:strat.value})}); }, 'Saved');
    card.append(el('div', {class:'top'}, el('div', {}, el('h3', {}, label(c), el('small', {}, (label(c)===c.provider_name ? '' : c.provider_name+' \u00b7 ')+c.base_url))),
      el('div', {class:'btns'}, el('button', {class:'btn ghost sm', on:{click:e=>models(c, card)}}, 'Fetch models'),
        el('button', {class:'btn danger sm', on:{click:()=>ask('Remove this connection?', 'Its saved keys are deleted from TiTia. Your account at the provider is not touched.', 'Remove', async()=>{ try{ await api('/api/connections/'+c.id, {method:'DELETE'}); toast('Removed'); reload(); }catch(e){ toast(e.message, true); } })}}, 'Remove'))));
    const keys = el('div', {style:'margin-top:8px'});
    if(!c.keys.length && c.needs_key) keys.append(el('p', {}, 'No API key yet. Add one below.'));
    c.keys.forEach(k => {
      const st = k.invalid ? el('span', {class:'pill bad'}, 'Rejected') : k.cooldown_seconds>0 ? el('span', {class:'pill warn'}, 'Resting '+Math.ceil(k.cooldown_seconds/60)+' min') : el('span', {class:'pill ok'}, 'Ready');
      keys.append(el('div', {class:'keyrow'}, el('span', {class:'l'}, k.label||'key'), el('span', {class:'mono'}, k.tail), st,
        el('span', {class:'muted', style:'font-size:12.5px'}, num(k.requests)+' used'),
        k.source==='env' ? el('span', {class:'pill'}, 'from environment') : el('button', {class:'btn danger sm', on:{click:()=>act(null, async()=>{ await api('/api/connections/'+c.id+'/keys/'+k.id, {method:'DELETE'}); reload(); })}}, 'Delete')));
    });
    card.append(keys);
    const nk = input('password', '', 'Paste another API key'), nl = input('text', '', 'Name (optional)');
    card.append(el('div', {class:'grid3', style:'margin-top:12px;align-items:end'}, fld('Add a key', nk), fld('Name', nl),
      el('div', {class:'fld'}, el('div', {class:'btns'}, el('button', {class:'btn sm', on:{click:e=>act(e.target, async()=>{ if(!nk.value.trim()) throw new Error('Paste a key first'); await api('/api/connections/'+c.id+'/keys', {method:'POST', ...jbody({api_key:nk.value.trim(), label:nl.value})}); reload(); }, 'Key added')}}, 'Add key'),
        c.keys.some(k=>k.invalid||k.cooldown_seconds>0) ? el('button', {class:'btn ghost sm', on:{click:()=>act(null, async()=>{ await api('/api/connections/'+c.id+'/reset', {method:'POST', ...jbody({})}); reload(); }, 'Keys reset')}}, 'Reset rests') : null))));
    if(c.keys.length>1) card.append(fld('When there are several keys', strat));
    card.append(el('div', {class:'mlist'}));
    return card;
  }

  async function models(c, card){
    const holder = card.querySelector('.mlist'); holder.innerHTML = ''; holder.append(el('p', {}, 'Asking '+label(c)+' for its models\u2026'));
    const r = await api('/api/connections/'+c.id+'/models');
    holder.innerHTML = '';
    if(r.error){ holder.append(el('p', {style:'color:var(--danger)'}, 'Could not list models: '+r.error), el('p', {}, 'You can still type a model name yourself below.'), manual(c)); return; }
    let freeOnly = r.free_count>0, q = '';
    const search = input('text', '', 'Search '+r.models.length+' models'), list = el('div', {class:'scrollbox'});
    const tgl = el('button', {class:'sw', role:'switch', type:'button', 'aria-checked':String(freeOnly), 'aria-label':'Free models only'});
    const draw = () => {
      list.innerHTML = '';
      const shown = r.models.filter(m => (!freeOnly || m.free) && m.id.toLowerCase().includes(q) ).slice(0, 150);
      if(!shown.length) list.append(el('div', {class:'empty2'}, 'No model matches.'));
      shown.forEach(m => list.append(el('div', {class:'modelrow'}, el('div', {class:'id'}, m.id),
        el('div', {class:'meta'}, m.free ? el('span', {class:'pill free'}, 'FREE') : null, m.context_length ? el('span', {}, num(m.context_length)+' tokens') : null, m.tools===false ? el('span', {class:'pill warn'}, 'no tool use') : m.tools ? el('span', {}, 'tool use OK') : null),
        el('div', {class:'acts'},
          el('button', {class:'btn sm', on:{click:()=>save({model:{connection:c.id, model:m.id, context_length:m.context_length||0}}, 'Now using '+m.id)}}, 'Use as main'),
          el('button', {class:'btn ghost sm', on:{click:()=>save({fallbacks:[...settings.fallbacks, {connection:c.id, model:m.id, context_length:m.context_length||0}]}, 'Added as backup')}}, 'Backup')))));
    };
    tgl.onclick = () => { freeOnly = !freeOnly; tgl.setAttribute('aria-checked', String(freeOnly)); draw(); };
    search.oninput = () => { q = search.value.trim().toLowerCase(); draw(); };
    holder.append(el('div', {class:'swrow'}, el('div', {}, el('b', {}, 'Free models only'), el('span', {class:'d'}, r.free_count+' of '+r.models.length+' are free'+(r.free_count?'':' (this provider does not label prices, so check its pricing page)'))), tgl), el('div', {class:'fld'}, search), list, manual(c));
    draw();
    if(r.models.some(m => m.tools===false)) holder.append(el('p', {class:'muted', style:'font-size:13px'}, 'TiTia needs a model that supports tool use to save memory, run commands and call skills. “no tool use” models can only chat.'));
  }
  function manual(c){
    const name = input('text', '', 'model name, e.g. gpt-4o-mini');
    return el('div', {class:'grid2', style:'margin-top:10px;align-items:end'}, fld('Or type a model name', name),
      el('div', {class:'fld'}, el('div', {class:'btns'}, el('button', {class:'btn sm', on:{click:()=>name.value.trim() ? save({model:{connection:c.id, model:name.value.trim()}}, 'Now using '+name.value.trim()) : toast('Type a model name', true)}}, 'Use as main'),
        el('button', {class:'btn ghost sm', on:{click:e=>act(e.target, async()=>{ if(!name.value.trim()) throw new Error('Type a model name'); const r = await api('/api/connections/'+c.id+'/test', {method:'POST', ...jbody({model:name.value.trim()})}); r.ok ? toast('Works: answered in '+r.ms+' ms') : toast(r.error||'Failed', true); })}}, 'Test'))));
  }

  function addForm(){
    const prov = select(providers.map(p => [p.id, p.name+(p.free?'  (free option)':'')]), (providers.some(p => p.id===window.PRESET_PROVIDER) && window.PRESET_PROVIDER) || 'openrouter'); window.PRESET_PROVIDER = null;
    const note = el('p', {class:'muted', style:'margin:-4px 0 12px;font-size:13.5px'});
    const url = input('text', '', ''), key = input('password', '', 'Paste the API key'), lab = input('text', '', 'Optional, e.g. “Work account”');
    const sync = () => { const p = providers.find(x => x.id===prov.value); url.value = p.base_url; url.disabled = p.id!=='custom' && !p.local; note.textContent = p.note || (p.local ? 'Runs on your own computer. No key needed.' : ''); key.closest('.fld').style.display = p.needs_key===false ? 'none' : ''; };
    prov.onchange = sync;
    const f = el('div', {class:'card', style:'border-style:dashed'}, el('h3', {}, 'Add a connection'), el('p', {}, 'Your key is stored only on this server, with owner-only file permissions. It is never shown again in full.'),
      el('div', {style:'height:12px'}), el('div', {class:'grid2'}, fld('Provider', prov), fld('Name', lab)), note, fld('Server address', url, 'Change this only for your own server (Ollama, LM Studio, vLLM) or any OpenAI-compatible service.'), fld('API key', key),
      el('button', {class:'btn', on:{click:e=>act(e.target, async()=>{ const p = providers.find(x => x.id===prov.value);
        if(p.needs_key!==false && !key.value.trim()) throw new Error('Paste the API key first');
        await api('/api/connections', {method:'POST', ...jbody({provider:prov.value, label:lab.value, base_url:url.value, api_key:key.value.trim()})}); reload(); }, 'Connected. Now fetch its models.')}}, 'Connect'));
    sync(); return f;
  }
}};
async function loadStatusDot(){ try{ const s = await api('/v1/status'); $('#dot').className = 'dot'+(s.ready?' ok':''); $('#who').textContent = 'Connected'; }catch(e){} }
