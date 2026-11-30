// Wiki V1 Stage 1 run grant (DESIGN 8.6 case 4c, 8.7 quota bar). Loaded after wiki-stage1-ops.js.
// The researcher writes the authorization words and ticks the consent boxes here; nothing is inferred from
// the launch limits. Reads use GET stage1-run-grant (never writes); the only write is POST stage1-run-grant.
const WSG_LIMIT_NAMES = v1Lazy([['model_calls', '模型调用'], ['search_calls', '检索'], ['source_reads', '读取来源'], ['rounds', '轮数'], ['seconds', '总秒数']]);
const WSG_OPS = v1Lazy([
 ['query', '检索（联网搜索公开文献）'], ['source', '取原文（读取公开来源）'], ['analyze-full-paper', '模型阅读全文'],
 ['agent-adoption', '自动采纳阅读结果（放权：读完每篇后台直接采纳，不用你逐篇确认）'], ['records', '整理记录'], ['delivery', '生成交付']]);
// Backend (project_stage1_run_grant.py OPERATIONS) accepts agent-adoption with no consent flag and no budget check, so it is
// never greyed out; it is opt-in (never ticked by default) because it hands the per-paper adoption decision to the agent.
const WSG_OPT_IN = ['agent-adoption'];
const WSG_REASONS = v1Lazy({
 'stage1-run-grant-zero-limits': '这次启动的运行上限是 0（或没有可用秒数），不会创建运行许可。要真实运行，请本机操作者用非零的运行上限重新启动。',
 'stage1-run-grant-not-enabled': '这次启动没有开启整轮运行（--enable-stage1-run，需要内容模型和公开来源），所以不能创建运行许可。',
 'stage1-run-grant-scope-not-ready': '这个课题还没有确认范围或检索计划，先确认范围。',
 'stage1-run-grant-renewal-refused': '这个版本已经有运行许可（有效、已过期或已撤销都算），不会续期或重复创建。',
 'stage1-run-grant-verification-required': '已保存的运行许可没有通过核对，暂时不能创建新的。'});
const WSG_STATUS = v1Lazy({active: ['done', '有效'], expired: ['block', '已过期'], revoked: ['err', '已撤销'], stale: ['block', '绑定的是旧版本'],
 invalid: ['err', '记录核对不通过'], 'clock-regressed': ['err', '时钟倒退，已停用'], none: ['idle', '还没有']});
const WSG_MAX_BYTES = 4096; // what the service accepts for an authorization reason
const WSG_LEASE = v1Lazy({open: '未用完', expired: '已过期', revoked: '已撤销', unreadable: '读不到租约记录', 'clock-regressed': '时钟倒退，已停用'});
const WSG_GRANT_REASONS = v1Lazy({'stage1-run-grant-ambiguous': '有不止一份许可对得上当前版本，服务没有选其中一份', 'stage1-run-grant-verification-required': '已保存的运行许可没有通过核对'});
const wsgForms = new Map();

function wsgFormFor(ref) {
 let form = wsgForms.get(ref);
 if (!form) {
  form = {ref, words: '', confirmed: false, ops: null, seconds: '', actions: '64', search: false, source: false,
   key: null, busy: false, result: null, reasons: {}};
  wsgForms.set(ref, form);
 }
 return form;
}
function wsgLimits() { return rt.meta?.run_limits || null; }
function wsgPositive(value) { return Number.isSafeInteger(value) && value > 0; }
function wsgZero() {
 const limits = wsgLimits();
 return !limits || !wsgPositive(limits.seconds) || !Object.values(limits).some(wsgPositive);
}
function wsgBytes(text) { return new TextEncoder().encode(text || '').length; }
// Every authorization card has its own reason box and its own confirmation: one reason is never reused.
const WSG_REASON_BUTTONS = {
 'authorize-plan': '[data-real-action="authorize-plan"]',
 'query-authorize': '[data-real-action="query-authorize"]',
 'followup-authorize': '[data-v7-workflow="followup-authorize"]'};
const WSG_REASON_TITLES = v1Lazy({
 'authorize-plan': '只授权这一次检索规划（Codex 规划查询，不检索）',
 'query-authorize': '只授权这一次已保存查询',
 'followup-authorize': '只授权这一次内容问答'});
function wsgReasonFor(action) {
 const form = wsgFormFor(rt.ref);
 return form.reasons[action] || (form.reasons[action] = {words: '', confirmed: false});
}
function wsgReasonGate(action) {
 const reason = wsgReasonFor(action);
 if (!reason.words.trim()) return v1t('先写下你的授权理由（原话）');
 if (wsgBytes(reason.words) > WSG_MAX_BYTES) return `${v1t('授权理由超过 {WSG_MAX_BYTES} 字节', {WSG_MAX_BYTES})}`;
 if (!reason.noConfirm && !reason.confirmed) return v1t('先勾选「我确认只授权这一件事」');
 return '';
}
// The words for one authorization, verbatim; empty unless written and confirmed on that card.
function wsgActionWords(action) {
 return wsgReasonGate(action) ? '' : wsgReasonFor(action).words;
}
function wsgClearReason(action) {
 delete wsgFormFor(rt.ref).reasons[action];
}

// What the researcher ticked at scope confirmation. A lane is only consented when ticked and the launch allows it.
function wsgScopeConsent() {
 const form = wsgFormFor(rt.ref), limits = wsgLimits() || {};
 return {
  external_search: form.search === true && wsgPositive(limits.seconds) && wsgPositive(limits.search_calls),
  public_source_read: form.source === true && wsgPositive(limits.seconds) && wsgPositive(limits.source_reads),
  browser_fallback: false};
}
function wsgFmtTime(value) {
 const at = typeof value === 'number' ? value * 1000 : Date.parse(value);
 return Number.isFinite(at) ? new Date(at).toLocaleString(v1DateLocale(), {hour12: false}) : v1t('未提供');
}
function wsgDuration(seconds) {
 if (!Number.isFinite(seconds)) return v1t('未提供');
 if (seconds <= 0) return v1t('0 秒');
 const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60), rest = Math.floor(seconds % 60);
 return [hours ? v1t('{n} 小时', {n: hours}) : '', minutes ? v1t('{n} 分', {n: minutes}) : '', !hours && rest ? v1t('{n} 秒', {n: rest}) : ''].filter(Boolean).join(' ');
}

// ---------- scope page: explicit consent boxes (replaces "limit > 0 means consent") ----------
function wsgConsentRow(field, key, label, count, detail) {
 const form = wsgFormFor(rt.ref), limits = wsgLimits(), allowed = wsgPositive(limits?.seconds) && wsgPositive(count);
 const why = allowed ? '' : v1t('这次启动的这项上限是 0，不能勾选；要用请本机操作者用非零的运行上限重新启动');
 return `<label class="ws-check"><input type="checkbox" data-wsg-consent="${field}" ${form[key] && allowed ? 'checked' : ''} ${allowed ? '' : 'disabled'}>
 <span><b>${label}</b>${v1t('：{detail}{why}', {detail: detail(count, limits?.seconds), why: why ? `<small class="ws-why" role="note">${esc(why)}</small>` : ''})}</span></label>`;
}
function wsgConsentCard() {
 const limits = wsgLimits();
 const zero = wsgZero();
 return `<section class="decide ws-decide ws-grant-consent" data-wsg-consent-card><span class="ws-label">${v1t('同意项（由你勾选）')}</span>
 <h2>${v1t('这个课题允许联网吗')}</h2>
 <p>${v1t('下面两项不勾，课题保存后就不会联网检索，也不能用它们创建运行许可。勾了不等于马上开始，只是把「同意」写进课题。')}</p>
 ${zero ? `<p class="ws-blocked">${v1t('这次启动的运行上限是 0：两项都不能勾，课题只能做不花额度的步骤。')}</p>` : ''}
 ${wsgConsentRow('external_search', 'search', v1t('同意外部检索'), limits?.search_calls,
  (n, s) => `${v1t('勾选表示：这个课题可以联网检索公开文献，最多')} <code>${esc(n)}</code> ${v1t('次检索，总共最多')} <code>${esc(s)}</code> ${v1t('秒（来自这次启动的上限）')}`)}
 ${wsgConsentRow('public_source_read', 'source', v1t('同意读取公开来源'), limits?.source_reads,
  (n, s) => `${v1t('勾选表示：可以读取公开来源的原文，最多')} <code>${esc(n)}</code> ${v1t('次，总共最多')} <code>${esc(s)}</code> ${v1t('秒（来自这次启动的上限）')}`)}
 ${wsgConfirmStep()}
 </section>`;
}

// The step before 「保存并确认范围」 really sends (gaps 3 and 14): each consent on its own line, what ticking and not ticking
// means, the unticked ones marked loudly. Nothing is saved until the second button is pressed.
function wsgConsentLines() {
 const ticked = wsgScopeConsent(), limits = wsgLimits() || {}, zero = !wsgPositive(limits.seconds);
 return [
  {field: 'external_search', label: v1t('同意外部检索'), on: ticked.external_search,
   yes: v1t('勾了：这个课题可以联网检索公开文献。'),
   no: v1t('没勾：这个课题之后不能联网检索，也就没有候选论文。范围保存后目前不能修改。')},
  {field: 'public_source_read', label: v1t('同意读取公开来源'), on: ticked.public_source_read,
   yes: v1t('勾了：这个课题可以读取公开来源的原文。'),
   no: v1t('没勾：这个课题之后不能取源、不能读全文，也就没有证据。范围保存后目前不能修改。')}
 ].map(row => ({...row, zero}));
}
function wsgConfirmStep() {
 const form = wsgFormFor(rt.ref);
 if (!form.confirming || wsReadonly()) return '';
 const lines = wsgConsentLines(), off = lines.filter(row => !row.on);
 const early = Date.now() - (form.confirmingAt || 0) < (typeof WS_STEP_DELAY_MS === 'number' ? WS_STEP_DELAY_MS : 600) ? v1t('请先看清上面的两项，半秒后可点') : '';
 const gate = (typeof wsScopeGate === 'function' ? wsScopeGate(apps[0]) : '') || early;
 return `<div class="ws-consent-step" data-wsg-confirm-step role="group" aria-label="${v1t('保存之前，请逐项确认两个同意项')}">
 <h3>${v1t('保存之前，请逐项确认两个同意项')}</h3>
 ${off.length ? `<p class="ws-blocked" role="alert">${wsTag('block', v1t('有 {n} 项没勾', {n: off.length}))} ${v1t('请确认你是故意不勾的。保存之后范围目前不能修改（需要后台）。')}</p>` : `<p class="wiki-s1-muted">${v1t('两项都勾了。保存之后范围目前不能修改（需要后台）。')}</p>`}
 <ul class="ws-consent-lines">${lines.map(row => `<li class="${row.on ? 'ws-consent-on' : 'ws-consent-off'}" data-wsg-consent-line="${row.field}" data-on="${row.on}">${wsTag(row.on ? 'done' : 'block', row.on ? v1t('勾了') : v1t('没勾'))} <b>${row.label}</b>${v1Colon()}${esc(row.on ? row.yes : row.no)}${row.zero && !row.on ? ` <small class="ws-why">${v1t('这次启动的上限是 0，这项勾不了。')}</small>` : ''}</li>`).join('')}</ul>
 <div class="ws-actions">${wsBtn(v1t('确认这些选择并保存'), `data-ws-confirm="${esc(form.confirming)}" data-ws-final`, gate, 'hs-button-primary')}<button type="button" class="hs-button" data-wsg-confirm-cancel>${v1t('返回修改')}</button></div></div>`;
}
// What the service really stored (project.settings.consent), read back, so a wrong tick is seen at once and not at source time.
function wsgConsentReadback() {
 const consent = rt.overview?.project?.settings?.consent;
 if (!consent || typeof consent !== 'object' || !wsScopeConfirmed()) return '';
 const word = value => value === true ? v1t('同意') : value === false ? v1t('不同意') : v1t('未提供');
 return `<section class="wiki-s1-card ws-consent-readback" data-ws-consent-readback>
 <p><b>${v1t('已保存的同意项')}</b>${v1Colon()}${v1t('外部检索 {a}；读取公开来源 {b}', {a: word(consent.external_search), b: word(consent.public_source_read)})}</p>
 ${consent.public_source_read === false ? `<p class="ws-blocked" role="status">${wsTag('block', v1t('不能取源'))} ${v1t('这个课题没有同意读取公开来源：不能取源、不能读全文，也就没有证据。范围保存后目前不能修改（需要后台）；要继续取源，只能新建课题并把两项同意都勾上。')}</p>` : ''}
 ${consent.external_search === false ? `<p class="ws-blocked" role="status">${wsTag('block', v1t('不能检索'))} ${v1t('这个课题没有同意外部检索：不能联网检索，也就没有候选论文。')}</p>` : ''}</section>`;
}

// ---------- run tab: words box, limits, validity, creation ----------
function wsgOpsAllowed(project) {
 const consent = project?.settings?.consent || {}, budgets = project?.settings?.budgets || {};
 return {
  query: consent.external_search === true && budgets.search_calls > 0 ? '' : v1t('课题没勾「同意外部检索」，或检索额度是 0'),
  source: consent.public_source_read === true && budgets.source_reads > 0 ? '' : v1t('课题没勾「同意读取公开来源」，或读取额度是 0'),
  'analyze-full-paper': budgets.model_calls > 0 ? '' : v1t('课题的模型调用额度是 0'),
  'agent-adoption': '', records: '', delivery: ''};
}
function wsgSelectedOps(project) {
 const form = wsgFormFor(rt.ref), allowed = wsgOpsAllowed(project);
 const base = form.ops || WSG_OPS.map(o => o[0]).filter(id => !allowed[id] && !WSG_OPT_IN.includes(id));
 return base.filter(id => !allowed[id]);
}
// While the confirm step is open only its own button may send; the original create button is off.
function wsgStepOpen(project) { return !!wsgFormFor(rt.ref).grantConfirming && wsgAdoptionOn(project); }
function wsgMainGate(summary, project) {
 return wsgStepOpen(project) ? v1t('请在下面的确认步骤里点确认') : wsgSubmitGate(summary, project);
}
function wsgAdoptionOn(project) { return wsgSelectedOps(project).includes('agent-adoption'); }
function wsgStepDelay() { return typeof WS_STEP_DELAY_MS === 'number' ? WS_STEP_DELAY_MS : 600; }
function wsgSubmitGate(summary, project) {
 const form = wsgFormFor(rt.ref);
 if (wsgReadonlyNow()) return v1t('这是历史归档，不能在这里改');
 const lock = typeof wsLock === 'function' ? wsLock() : '';
 if (lock) return lock;
 if (form.busy) return v1t('正在提交，请稍等');
 if (!summary.grant_creation?.available) return WSG_REASONS[summary.grant_creation?.reason] || v1t('现在不能创建运行许可');
 if (!form.words.trim()) return v1t('请先写下你的授权理由（原话）');
 if (wsgBytes(form.words) > WSG_MAX_BYTES) return `${v1t('授权理由超过 {WSG_MAX_BYTES} 字节', {WSG_MAX_BYTES})}`;
 if (!wsgSelectedOps(project).length) return v1t('至少选一项要做的操作');
 const max = summary.grant_creation.max_seconds, seconds = Number(form.seconds || max);
 if (!Number.isSafeInteger(seconds) || seconds < 1 || seconds > max) return `${v1t('最长秒数要是 1 到 {max} 的整数', {max})}`;
 const actions = Number(form.actions);
 if (!Number.isSafeInteger(actions) || actions < 1 || actions > 512) return v1t('动作数上限要是 1 到 512 的整数');
 if (!form.confirmed) return v1t('请先勾选确认');
 return '';
}
function wsgReadonlyNow() { return typeof wsReadonly === 'function' && !!wsReadonly(); }
function wsgLimitsTable(limits, caption) {
 return `<table class="ws-limits"><caption>${esc(caption)}</caption><thead><tr>${WSG_LIMIT_NAMES.map(([, name]) => `<th scope="col">${name}</th>`).join('')}</tr></thead>
 <tbody><tr>${WSG_LIMIT_NAMES.map(([key]) => `<td><code>${esc(limits?.[key] ?? v1t('未提供'))}</code></td>`).join('')}</tr></tbody></table>`;
}
function wsgExisting(run) {
 const [kind, label] = WSG_STATUS[run.status] || WSG_STATUS.none;
 if (run.status === 'none') return `<p class="wiki-s1-muted">${v1t('这个版本还没有运行许可。')}</p>`;
 const rows = [];
 if (run.limits) rows.push(wsgLimitsTable(run.limits, v1t('这份许可的上限')));
 const facts = [];
 if (run.operations) facts.push([v1t('能做的操作'), run.operations.map(id => (WSG_OPS.find(o => o[0] === id) || [id, id])[1]).join(v1t('、'))]);
 if (run.max_actions != null) facts.push([v1t('动作数'), `${run.actions_used ?? 0} / ${run.max_actions}`]);
 if (run.expires_at != null) facts.push([v1t('有效到'), wsgFmtTime(run.expires_at) + (run.status === 'active' ? `${v1t('（还剩 {n}）', {n: wsgDuration(run.remaining_seconds)})}` : '')]);
 if (run.lease?.state) facts.push([v1t('许可租约'), WSG_LEASE[run.lease.state] || v1t('服务给了没见过的状态（原值见下方）')]);
 if (run.user_input) facts.push([v1t('你当时写的理由'), run.user_input]);
 if (run.status === 'stale') facts.push([v1t('说明'), `${v1t('这个课题换了版本，旧版本的 {n} 份许可不再适用，不会续期', {n: run.stale_count ?? ''})}`]);
 if (run.reason) facts.push([v1t('说明'), WSG_GRANT_REASONS[run.reason] || wsPlain(run.reason)]);
 const raw = wsRaw([run.reason, run.lease?.state && !WSG_LEASE[run.lease.state] ? run.lease.state : null]);
 return `<p>${wsTag(kind, label)}</p>${rows.join('')}<dl class="ws-grant-facts">${facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>${raw}`;
}
function wsgResultNote(form) {
 const result = form.result;
 if (!result) return '';
 if (result.ok) return `<div class="ws-ok" role="status">${v1t('{tag} {what}有效到 {until}。这只是授权，没有开始运行。', {tag: wsTag('done', v1t('已创建')), what: result.replayed ? v1t('同一个请求已保存过，没有重复创建。') : v1t('运行许可已保存。'), until: esc(wsgFmtTime(result.expires_at))})}</div>`;
 const extra = result.recorded ? ' ' + v1t('这次尝试已作为失败记录保存，重试会用新的请求键。') : ' ' + v1t('没有写入任何东西。');
 return `<div class="live-error ws-err" role="alert">${wsTag('err', v1t('被拒绝'))} ${esc(result.reason || v1t('服务没有给出原因'))}${extra}</div>`;
}
// Next to the agent-adoption box: what ticking means, and the one thing the page can only advise on (backend does not enforce it).
function wsgOpNote(id, chosen) {
 if (id !== 'agent-adoption') return '';
 const lone = chosen.has(id) && !chosen.has('analyze-full-paper');
 return `<small class="ws-op-note" data-wsg-op-note="${id}" role="note">${v1t('勾了：后台读完每篇论文后会自动采纳阅读结果，写入代理筛选决定和证据主张，不用你逐篇确认。这是放权，默认不勾。')}</small>`
  + (lone ? `<small class="ws-why" data-wsg-adoption-alone role="note">${v1t('没勾「模型阅读全文」，就没有阅读结果可以采纳。后端不强制这一点，页面只是提醒。')}</small>` : '');
}
// What the grant covers and what still needs the researcher. Every statement is read from backend source:
// adopt writes the model's screening decision (project_agent_analysis.py:298, decision from project_analysis_events.py:244-252,
// include/exclude/pending project_semantic_analysis.py:126,179-181) and the model's claims (:310-320, project_analysis_events.py:195-222);
// the coverage gate does not tell agent from person (stage1_coverage/policy.py:7-18, blocker :171-173); agent-marked, not human reviewed
// (project_agent_analysis.py:349-352); reviews left to a person (project_stage1_run_continuation.py:320-324). The marker the
// delivery carries is #589's (stage1_deliverable/review_provenance.py:22-39, an agent decision stays agent-screened until a person
// records a confirming or overriding one, :60-83); the page shows it with v1ReviewTag (wiki-v1-text.js).
function wsgCoverageHtml() {
 const effects = [
  v1t('按模型的判断，写入一条纳入、排除或待定的代理筛选决定。'),
  v1t('把模型提出的证据主张写进账本。'),
  v1t('这些决定和主张计入覆盖门。覆盖门不区分人和代理：代理写下的纳入或排除，会让这篇不再算待审，影响能否停止检索。'),
  // stage1_ledger/handoff.py:43-56 (the Stage 2 paper list = newest decision include, person or agent); :108 (stop-sufficient needed)
  v1t('代理写下的纳入，会让这篇进入交付里交给 Stage 2 的论文清单，也会通过覆盖门影响能否进入 Stage 2；正式放行仍要你本人做。'),
  v1t('它们都标为代理产生，不算你本人已审，也不算接受科学结论。')];
 const later = [
  v1t('之后仍要你本人做的审阅（后端列为必须由人完成的外部审阅）：内容 Core 审阅、同版本 Wiki 审阅、正式的 Stage 1 到 Stage 2 放行。'),
  v1t('失败的篇：一篇模型阅读失败，整个队列会停，现在不会自动跳过这一篇。'),
  v1t('许可只管授权。要让后台真的往下跑，还要由本机操作者带着同意书重新启动服务：先建课题，再写同意书，再重启。做法见快速上手文档的「真实运行」一节。')];
 return `<div class="ws-grant-coverage" data-wsg-coverage><h3>${v1t('这份许可覆盖到哪一步，之后哪一步还要你来')}</h3>
 <p>${v1t('能自动做：已勾选的检索、取原文、模型阅读全文、整理记录、生成交付。')}</p>
 <p><b>${v1t('勾了「自动采纳阅读结果」后，后台读完每篇论文会做这四件事：')}</b></p>
 <ol data-wsg-adoption-effects>${effects.map(row => `<li>${esc(row)}</li>`).join('')}</ol>
 <p data-wsg-adoption-marker>${v1t('交付和页面会把这些篇标为 {tag}，直到你本人记下确认或推翻的筛选决定。', {tag: v1ReviewTag('agent-unreviewed')})}</p>
 <p>${v1t('没勾自动采纳：后台没有权限做上面四件事，读完后会停在采纳这一步，不会写入任何筛选决定或证据主张。')}</p>
 <h4>${v1t('之后仍然要你')}</h4><ul>${later.map(row => `<li>${esc(row)}</li>`).join('')}</ul></div>`;
}
// The step before the grant is really created, only when agent-adoption is ticked (the only delegation in this form).
function wsgGrantConfirmStep(summary, project) {
 const form = wsgFormFor(rt.ref);
 if (!form.grantConfirming || !wsgAdoptionOn(project)) return '';
 const chosen = new Set(wsgSelectedOps(project));
 const early = Date.now() - (form.grantConfirmingAt || 0) < wsgStepDelay() ? v1t('请先看清上面的说明，半秒后可点') : '';
 const gate = wsgSubmitGate(summary, project) || early;
 return `<div class="ws-consent-step" data-wsg-grant-confirm-step role="group" aria-label="${v1t('创建许可之前，请确认这一项放权')}">
 <h3>${v1t('创建许可之前，请确认这一项放权')}</h3>
 <p class="ws-blocked" role="alert" data-wsg-adoption-line>${wsTag('block', v1t('放权'))} ${v1t('{name}：{detail}', {name: `<b>${v1t('自动采纳阅读结果')}</b>`, detail: v1t('勾了。后台读完每篇论文后，会按模型的判断写入纳入、排除或待定的代理筛选决定，并把模型提出的证据主张写进账本。这些计入覆盖门，但标为代理产生，不算你本人已审。不再逐篇问你，许可创建后不能改。')})}</p>
 ${chosen.has('analyze-full-paper') ? '' : `<p class="ws-why" role="note">${v1t('没勾「模型阅读全文」，就没有阅读结果可以采纳。')}</p>`}
 <p data-wsg-step-limits>${v1t('这份许可的上限：最长 {seconds} 秒，最多 {actions} 个动作；模型调用、检索和读取来源的额度见上面的上限。', {seconds: esc(form.seconds || summary.grant_creation.max_seconds), actions: esc(form.actions)})}</p>
 <div class="ws-actions">${wsBtn(v1t('确认放权并创建运行许可'), 'data-wsg-submit data-wsg-final', gate, 'hs-button-primary')}<button type="button" class="hs-button" data-wsg-grant-cancel>${v1t('返回修改')}</button></div></div>`;
}
function wsgFormHtml(summary, project) {
 const form = wsgFormFor(rt.ref), allowed = wsgOpsAllowed(project), chosen = new Set(wsgSelectedOps(project));
 const max = summary.grant_creation.max_seconds, gate = wsgMainGate(summary, project);
 const bytes = wsgBytes(form.words);
 return `<div class="ws-grant-form">
 <label class="ws-wide ws-grant-words">${v1t('只用于创建这份运行许可的授权理由（原话，必填，原样保存）')}<textarea data-wsg-words rows="3" placeholder="${v1t('例如：我授权这一轮 Stage 1 只在上限内检索和读取，到上限就停。')}">${esc(form.words)}</textarea>
 <small data-wsg-count>${bytes > WSG_MAX_BYTES ? `${v1t('超过 {WSG_MAX_BYTES} 字节', {WSG_MAX_BYTES})}` : `${v1t('{bytes} / {WSG_MAX_BYTES} 字节。这句话只用于创建许可，不会用到别的授权。', {bytes, WSG_MAX_BYTES})}`}</small></label>
 <fieldset class="ws-grant-ops"><legend>${v1t('这份许可允许做什么')}</legend>${WSG_OPS.map(([id, name]) => `<label class="ws-check"><input type="checkbox" data-wsg-op="${id}" ${chosen.has(id) ? 'checked' : ''} ${allowed[id] ? 'disabled' : ''}> <span>${esc(name)}${allowed[id] ? `<small class="ws-why" role="note">${esc(allowed[id])}</small>` : ''}${wsgOpNote(id, chosen)}</span></label>`).join('')}</fieldset>
 ${wsgCoverageHtml()}
 <div class="ws-grid"><label>${v1t('最长总秒数（最多 {n}）', {n: esc(max)})}<input data-wsg-seconds type="number" min="1" max="${esc(max)}" value="${esc(form.seconds || max)}"></label>
 <label>${v1t('动作数上限（最多 512）')}<input data-wsg-actions type="number" min="1" max="512" value="${esc(form.actions)}"></label></div>
 <p class="wiki-s1-muted">${v1t('有效期最长 {n}（取这次启动的秒数上限、课题保存的秒数和服务的 3 小时上限里最小的）。过期不会自动续期。', {n: esc(wsgDuration(max))})}</p>
 <label class="ws-check"><input type="checkbox" data-wsg-confirm ${form.confirmed ? 'checked' : ''}> <span>${v1t('我确认：这份许可只在上面的上限内、对这个课题的这个版本和这份检索计划有效。选方向和对评审的决定仍然由我本人做。')}</span></label>
 <div class="ws-actions">${wsBtn(v1t('创建 Stage 1 运行许可'), 'data-wsg-submit', gate, 'hs-button-primary')}</div>
 ${wsgGrantConfirmStep(summary, project)}</div>`;
}
function wsgCardHtml() {
 const project = rt.overview?.project, cache = rt.wsg;
 const head = `<div class="ws-head"><h3>${v1t('运行许可与授权理由')}</h3><small>${v1t('创建许可只是授权，不会开始运行，也不会调用模型或检索。')}</small></div>`;
 if (!project) return '';
 const limits = wsgLimits();
 const launch = limits ? wsgLimitsTable(limits, v1t('这次启动的运行上限（许可不能超过它）')) : `<p class="wiki-s1-muted">${v1t('没有读到这次启动的运行上限。')}</p>`;
 let body;
 if (wsgZero()) {
  body = `<div class="ws-quota ws-quota-gray" data-wsg-state="zero"><b>${v1t('不能创建')}</b><span>${esc(WSG_REASONS['stage1-run-grant-zero-limits'])}</span></div>
  <div class="ws-actions">${wsBtn(v1t('创建 Stage 1 运行许可'), 'data-wsg-submit', WSG_REASONS['stage1-run-grant-zero-limits'], 'hs-button-primary')}</div>`;
 } else if (!cache || cache.state === 'loading') body = `<p class="wiki-s1-muted" data-wsg-state="loading">${v1t('正在读取运行许可状态…')}</p>`;
 else if (cache.state === 'error') body = `<div class="live-error ws-err" role="alert" data-wsg-state="error">${wsTag('err', v1t('没读到'))} ${esc(cache.reason || v1t('读取运行许可状态失败'))}</div>`;
 else {
  const summary = cache.value, form = wsgFormFor(rt.ref);
  const consent = summary.consent || {}, stage1 = consent.stages?.stage1;
  const line = !consent.present ? v1t('这次启动没有带同意书（逐步授权照常可用）') : consent.valid ? `${(stage1?.covered ? v1t('同意书有效，覆盖 Stage 1，有效到 {until}', {until: wsgFmtTime(consent.expires_at)}) : v1t('同意书有效，但没覆盖 Stage 1，有效到 {until}', {until: wsgFmtTime(consent.expires_at)}))}` : `${v1t('同意书用不了：{n}', {n: (typeof wsConsentBlocks === 'object' && wsConsentBlocks[consent.reason]?.[1]) || wsPlain(consent.reason)})}`;
  body = `<p class="wiki-s1-muted" data-wsg-state="read">${esc(line)}</p>${consent.reason && !consent.valid && consent.present ? wsRaw(consent.reason) : ''}${wsgExisting(summary.run_grant || {status: 'none'})}${wsgResultNote(form)}
  ${summary.grant_creation?.available ? wsgFormHtml(summary, project) : `<div class="ws-quota ws-quota-gray"><b>${v1t('现在不能创建')}</b><span>${esc(WSG_REASONS[summary.grant_creation?.reason] || summary.grant_creation?.reason || v1t('服务没有给出原因'))}</span></div>
  <div class="ws-actions">${wsBtn(v1t('创建 Stage 1 运行许可'), 'data-wsg-submit', WSG_REASONS[summary.grant_creation?.reason] || v1t('现在不能创建运行许可'), 'hs-button-primary')}</div>`}`;
 }
 return `<section class="wiki-s1-card ws-rungrant" data-wsg-card aria-label="${v1t('运行许可')}">${head}${launch}${body}</section>`;
}

// ---------- hooks into the existing Stage 1 page (nothing in wiki-stage1-ops.js is edited) ----------
function wsgKey() { const p = rt.overview?.project; return JSON.stringify([rt.ref, p?.input_version, p?.revision]); }
async function wsgLoad(force = false) {
 const key = wsgKey(), ref = rt.ref;
 if (!ref || !rt.overview?.project || wsgZero() || (!force && rt.wsg?.key === key)) return;
 rt.wsg = {key, state: 'loading'};
 let next;
 try {
  const response = await fetch(projectPath(ref, 'stage1-run-grant'), {headers: {Authorization: 'Bearer ' + window.RESEARCH_PROJECTS.credential}, cache: 'no-store', credentials: 'same-origin'});
  const value = await response.json().catch(() => ({}));
  next = response.ok ? {key, state: 'read', value} : {key, state: 'error', reason: value.reason || value.error || 'HTTP ' + response.status};
 } catch (error) { next = {key, state: 'error', reason: String(error.message || error)}; }
 if (ref !== rt.ref || wsgKey() !== key) return;
 rt.wsg = next;
 livePaint();
}
async function wsgSubmit() {
 const trigger = (typeof v1Trigger === 'function' ? v1Trigger() : null);
 const project = rt.overview?.project, cache = rt.wsg, form = wsgFormFor(rt.ref);
 if (!project || cache?.state !== 'read' || wsgSubmitGate(cache.value, project)) return;
 if (wsgAdoptionOn(project)) {
  // agent-adoption hands the per-paper decision to the agent: the first press only opens the step, the grant goes out on the next
  if (!form.grantConfirming) {
   form.grantConfirming = true; form.grantConfirmingAt = Date.now();
   livePaint();
   setTimeout(() => livePaint(), wsgStepDelay() + 50); // the final button is enabled by the repaint
   return;
  }
  if (Date.now() - (form.grantConfirmingAt || 0) < wsgStepDelay()) return; // second press of a double click
 }
 form.grantConfirming = false;
 const max = cache.value.grant_creation.max_seconds, ref = rt.ref;
 form.key = form.key || 'wsg-' + (globalThis.crypto?.randomUUID?.() || String(Date.now()) + Math.random().toString(16).slice(2));
 if (typeof v1Precheck === 'function' && v1Precheck('stage1-run-grant', trigger)) return;
 form.busy = true; form.result = null; livePaint();
 const body = {key: form.key, input_version: project.input_version, brief_sha256: project.brief_sha256,
  plan_manifest_sha256: project.plan?.manifest_sha256, user_input: form.words, confirmed: true, operations: wsgSelectedOps(project),
  max_seconds: Number(form.seconds || max), max_actions: Number(form.actions)};
 try {
  if (typeof v1WriteGuard === 'function') v1WriteGuard('stage1-run-grant', trigger);
  const response = await fetch(projectPath(ref, 'stage1-run-grant'), {method: 'POST', cache: 'no-store', credentials: 'same-origin',
   headers: {Authorization: 'Bearer ' + window.RESEARCH_PROJECTS.credential, 'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const value = await response.json().catch(() => ({}));
  form.result = response.ok ? {ok: true, replayed: value.replayed, expires_at: value.expires_at}
   : {ok: false, reason: value.reason || value.error || 'HTTP ' + response.status, recorded: value.recorded_as_failed === true};
  form.key = null; // an answer arrived; the next attempt is a new request
  if (response.ok) form.ops = null; // the opt-in delegation must not stay ticked for the next permit in this page session
 } catch (error) {
  form.result = error?.v1Refused ? {ok: false, reason: error.v1Text || v1t('这次没有发送：请切到简体中文再继续'), recorded: false, notSent: true, key: null}
   : {ok: false, reason: v1t('没连上服务，结果不确定：先刷新看运行许可状态，不要重复提交'), recorded: false};
  if (error?.v1Refused) form.key = null;
 }
 form.busy = false;
 if (ref !== rt.ref) return;
 await wsgLoad(true);
 livePaint();
}
const wsgPrevScopePage = wsScopePage;
wsScopePage = function (app) {
 const html = wsgPrevScopePage(app);
 if (wsReadonly()) return html;
 const marker = '<section class="decide ws-decide"';
 const at = html.indexOf(marker);
 return at < 0 ? html : html.slice(0, at) + wsgConsentCard() + html.slice(at);
};
const wsgPrevRunTab = wsRunTab;
wsRunTab = function (app) {
 const html = wsgPrevRunTab(app);
 const marker = '<div class="ws-ps-head">';
 const at = html.indexOf(marker);
 return at < 0 ? html : html.slice(0, at) + wsgConsentReadback() + wsgCardHtml() + html.slice(at);
};
function wsgPatchSubmit(app) {
 const cache = rt.wsg, project = rt.overview?.project;
 const button = app.el.querySelector('[data-wsg-submit]');
 if (!button || cache?.state !== 'read' || !project) return;
 const reason = wsgMainGate(cache.value, project);
 button.disabled = !!reason || button.dataset.v1Gated === '1';
 const why = button.parentElement.querySelector('.ws-why');
 if (why) { why.textContent = reason; why.hidden = !reason; }
}
function wsgBoxHtml(app, action, needsConfirm) {
 const reason = wsgReasonFor(action), bytes = wsgBytes(reason.words);
 return `<div class="ws-reason" data-wsg-reason="${action}"><label>${v1t('你的授权理由（原话，必填）')}<textarea data-wsg-reason-words="${action}" rows="2">${esc(reason.words)}</textarea>
 <small data-wsg-reason-count="${action}">${bytes > WSG_MAX_BYTES ? `${v1t('超过 {WSG_MAX_BYTES} 字节', {WSG_MAX_BYTES})}` : `${v1t('{bytes} / {WSG_MAX_BYTES} 字节', {bytes, WSG_MAX_BYTES})}`}</small></label>
 ${needsConfirm ? `<label class="ws-check"><input type="checkbox" data-wsg-reason-confirm="${action}" ${reason.confirmed ? 'checked' : ''}> <span>${v1t('我确认：{n}。理由只用于这一次，提交后清空。', {n: esc(WSG_REASON_TITLES[action])})}</span></label>` : `<small>${v1t('理由只用于这一次，提交后清空。')}</small>`}
 <small class="ws-why" data-wsg-reason-why="${action}" role="note"></small></div>`;
}
function wsgApplyReasonGate(root, action) {
 for (const box of root.querySelectorAll(`[data-wsg-reason="${action}"]`)) {
  const button = box.parentElement.querySelector(WSG_REASON_BUTTONS[action]);
  if (!button) continue;
  const reason = wsgReasonGate(action);
  button.disabled = button.dataset.wsgBase === '1' || !!reason || button.dataset.v1Gated === '1';
  const why = box.querySelector(`[data-wsg-reason-why="${action}"]`);
  why.textContent = reason; why.hidden = !reason;
  const count = box.querySelector(`[data-wsg-reason-count="${action}"]`), bytes = wsgBytes(wsgReasonFor(action).words);
  count.textContent = bytes > WSG_MAX_BYTES ? `${v1t('超过 {WSG_MAX_BYTES} 字节', {WSG_MAX_BYTES})}` : `${v1t('{bytes} / {WSG_MAX_BYTES} 字节', {bytes, WSG_MAX_BYTES})}`;
  const field = box.querySelector('[data-wsg-reason-words]');
  if (field && field !== document.activeElement && field.value !== wsgReasonFor(action).words) field.value = wsgReasonFor(action).words;
  const tick = box.querySelector('[data-wsg-reason-confirm]');
  if (tick) tick.checked = wsgReasonFor(action).confirmed;
 }
}
function wsgInjectReasons(app) {
 if (typeof wsReadonly === 'function' && wsReadonly()) return;
 // The plan card used to say the authorization has no reason item; it does now, and the box below collects it.
 for (const line of app.el.querySelectorAll('[data-ws-grant="plan"] [data-wsg-no-reason]')) line.hidden = true;
 for (const [action, selector] of Object.entries(WSG_REASON_BUTTONS)) {
  for (const button of app.el.querySelectorAll(selector)) {
   if (button.dataset.wsgPrepared === '1' || button.closest('[hidden]')) continue; // retired old controls stay untouched
   button.dataset.wsgPrepared = '1';
   const anchor = button.closest('.ws-actions') || button.closest('.ws-btn') || button;
   button.dataset.wsgBase = button.disabled ? '1' : '0';
   // The plan card already has its own confirmation box; do not ask twice.
   const needsConfirm = !button.closest('[data-ws-grant]');
   wsgReasonFor(action).noConfirm = !needsConfirm;
   anchor.insertAdjacentHTML('beforebegin', wsgBoxHtml(app, action, needsConfirm));
   wsgApplyReasonGate(app.el, action);
  }
 }
}
const wsgPrevAfter = v7AfterRender;
v7AfterRender = function (app) {
 wsgPrevAfter(app);
 wsgInjectReasons(app);
 if (!wsOpsActive(app) || !app.el.querySelector('[data-wiki-s1]')) return;
 if (app.el.querySelector('[data-wsg-card]')) wsgLoad();
};
document.addEventListener('input', event => {
 const target = event.target, app = apps[0];
 if (app && target.matches?.('[data-wsg-reason-words]')) {
  wsgReasonFor(target.dataset.wsgReasonWords).words = target.value;
  wsgApplyReasonGate(app.el, target.dataset.wsgReasonWords);
  return;
 }
 if (!app || !target.closest?.('[data-wsg-card]')) return;
 const form = wsgFormFor(rt.ref);
 if (target.matches('[data-wsg-words]')) {
  form.words = target.value;
  const count = target.parentElement.querySelector('[data-wsg-count]'), bytes = wsgBytes(form.words);
  if (count) count.textContent = bytes > WSG_MAX_BYTES ? `${v1t('超过 {WSG_MAX_BYTES} 字节', {WSG_MAX_BYTES})}` : `${v1t('{bytes} / {WSG_MAX_BYTES} 字节。这句话只用于创建许可，不会用到别的授权。', {bytes, WSG_MAX_BYTES})}`;
 } else if (target.matches('[data-wsg-seconds]')) form.seconds = target.value;
 else if (target.matches('[data-wsg-actions]')) form.actions = target.value;
 else return;
 wsgPatchSubmit(app);
});
document.addEventListener('change', event => {
 const target = event.target, form = wsgFormFor(rt.ref);
 if (target.matches?.('[data-wsg-reason-confirm]') && apps[0]) {
  wsgReasonFor(target.dataset.wsgReasonConfirm).confirmed = target.checked;
  wsgApplyReasonGate(apps[0].el, target.dataset.wsgReasonConfirm);
  return;
 }
 if (target.matches?.('[data-wsg-consent]')) {
  form[target.dataset.wsgConsent === 'external_search' ? 'search' : 'source'] = target.checked;
  livePaint();
 } else if (target.matches?.('[data-wsg-confirm]')) { form.confirmed = target.checked; livePaint(); }
 else if (target.matches?.('[data-wsg-op]')) {
  const chosen = new Set(wsgSelectedOps(rt.overview?.project));
  if (target.checked) chosen.add(target.dataset.wsgOp); else chosen.delete(target.dataset.wsgOp);
  form.ops = [...chosen];
  form.grantConfirming = false;
  livePaint();
 }
});
document.addEventListener('click', event => {
 const cancel = event.target.closest?.('[data-wsg-confirm-cancel]');
 if (cancel) { wsgFormFor(rt.ref).confirming = null; livePaint(); return; }
 if (event.target.closest?.('[data-wsg-grant-cancel]')) { wsgFormFor(rt.ref).grantConfirming = false; livePaint(); return; }
 const button = event.target.closest?.('[data-wsg-submit]');
 if (button && !button.disabled) wsgSubmit();
});
