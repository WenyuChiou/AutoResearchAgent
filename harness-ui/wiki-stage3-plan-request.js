// ---------- Stage 3 「请求生成计划」 (DESIGN 8.13 Stage 3 lower row; 8.0 wording) ----------
// Backend (project_stage3_http.py / project_stage3_planning.py): GET stage3/planning gives default_request and
// dispatch_action "prepare-then-confirm-run". POST …/prepare saves the planning intent with zero model calls and
// returns the job (status intent-recorded, request_sha256). POST …/run with that request, request_sha256 and
// confirmed:true answers 202 and then makes the one planning call (model). POST …/inspect is read-only; POST
// …/recover needs a recovery pin trusted by the Host (recovery_pin_available) and never dispatches again.
// The request key is fixed by the service, so a repeated prepare or run returns the saved job instead of a second
// dispatch; nothing here retries on its own.
// unknown: a run sent from this page whose answer never came back (network, timeout); kept per topic so leaving and
// returning cannot bring the grant card back. Only a read-only inspect settles it (review P1-2). A Map by topic, so an
// unknown outcome on one topic does not replace another topic's (review P2-10).
// check: the request_sha256 of the prepared job the user ticked for; a different prepare voids it (review P2-2).
// busy: requests in flight, per topic (review P2-3), so leaving and coming back does not forget one.
// notRun: per topic, the request_sha256 that a read-only inspect answered as still intent-recorded (never dispatched).
// It lets a timed-out submission leave 「结果未知」 instead of staying there until the Host restarts (review P2-9).
const wikiS3Req = {busy:new Map(), error:null, ref:null, check:null, recoverCheck:null, inspected:null, unknown:new Map(), notRun:new Map()};
function wikiS3ReqTicked(job) { return !!job?.request_sha256 && wikiS3Req.check === job.request_sha256; }
function wikiS3ReqRecoverTicked(job) { return !!job?.request_sha256 && wikiS3Req.recoverCheck === job.request_sha256; }

function wikiS3ReqLock() {
 if (rt.loading) return v1t('正在读取保存记录');
 if (rt.busy || wikiS3Req.busy.has(rt.ref)) return v1t('正在保存，请稍等');
 if (rt.pending) return v1t('上次提交的结果还没确认，先核对');
 if (rt.controlHeld) return v1t('有一条回执还没核对，先到操作历史里核对');
 return '';
}
function wikiS3ReqState(view) {
 if (wikiS3Req.ref !== rt.ref) Object.assign(wikiS3Req, {error:null, ref:rt.ref, check:null, recoverCheck:null, inspected:null});
 // The latest read always wins (review P2-4): the answer of a read-only inspect is a snapshot and is used only while
 // the read has not brought a job back. Otherwise a state that changed after the check could bring back the grant.
 const job = view?.job || (wikiS3Req.inspected?.key === view?.default_request?.key ? wikiS3Req.inspected : null);
 return {job, error:wikiS3Req.error};
}
// Returns {tone, tag, text, buttons, grant, detail} for the lower row, or null when there is nothing to request.
function wikiS3RequestLine(view) {
 if (!view) return v93.busy ? {tone:'run', tag:v1t('正在读取'), text:v1t('正在读取规划状态，不会重新生成'), buttons:[]} : null;
 if (view.plan) return null; // saved plan: the block collapses into the status bar (8.13)
 const {job, error} = wikiS3ReqState(view);
 const read = {label:v1t('查看保存状态'), act:'read'};
 const lock = wikiS3ReqLock();
 // Only what the planning view itself says decides the gate (review P1-3). Planning has its own profile; the run's
 // run_limits do not bind it, so a "planning configured, all run limits 0" start must not lock this entry.
 const configured = view.planning_configured === true && view.dispatch_action === 'prepare-then-confirm-run' && view.default_request;
 const blockers = Array.isArray(view.planning_blockers) ? view.planning_blockers : [];
 const gate = lock || (view.dispatch_action === 'needs-information' ? v1t('还缺规划需要的信息，原因在技术细节里') : !configured ? v1t('这次启动没有提供规划配置，不能生成计划') : '');
 const detail = [error?.code, view.submission_error?.code, job?.status, job?.outcome, ...blockers.map(item => typeof item === 'string' ? item : JSON.stringify(item))].filter(Boolean);
 // The saved job comes first (review P1-1): a submission_error next to an execution-unknown or completed job must
 // not turn an uncertain or finished result into "blocked", nor hide the read-only check.
 if (view.submission_in_progress || job?.status === 'dispatching') return {tone:'run', tag:v1t('处理中'), detail, text:v1t('正在生成计划和评审。不需要你操作'), buttons:[read]};
 const inspect = {label:v1t('只读核对'), act:'inspect', gate:lock};
 if (job?.status === 'execution-unknown') return {tone:'warn', tag:v1t('结果未知'), detail,
  text:view.recovery_pin_available ? v1t('上次生成的结果还不清楚。原请求已保留，不会自动重发；先只读核对，也可以从已保存的结果恢复（只挂上已经保存的结果，不会重新生成）') : v1t('上次生成的结果还不清楚。原请求已保留，不会自动重发；先只读核对'),
  // Recovery is a persistent write (review P2-7): it needs its own tick, like the grant.
  recoverConfirm:!!view.recovery_pin_available,
  buttons:[inspect, ...(view.recovery_pin_available ? [{label:v1t('从已保存结果恢复'), act:'recover', gate:lock || (wikiS3ReqRecoverTicked(job) ? '' : v1t('请先勾选确认'))}] : []), read]};
 if (job?.status === 'completed' && job.outcome === 'failed') return {tone:'err', tag:v1t('规划失败'), detail, text:v1t('规划已失败，原失败记录会保留'), buttons:[{label:v1t('看失败记录'), act:'failure'}]};
 if (job?.status === 'completed' && job.outcome === 'saved') return {tone:'run', tag:v1t('计划已保存'), detail, text:v1t('计划已保存，正在读取'), buttons:[read]};
 const mine = wikiS3Req.unknown.get(rt.ref);
 const unknown = mine && (!job || job.status === 'intent-recorded') && job?.request_sha256 === mine.sha ? mine : null;
 if (unknown) return {tone:'warn', tag:v1t('结果未知'), detail:[unknown.code, ...detail],
  text:v1t('刚才的生成请求没有收到回答，结果还不清楚：模型可能已经调用过。不会重发；先只读核对'), buttons:[inspect, read]};
 if (error?.v1Refused) return {tone:'warn', tag:v1t('被拦下'), detail, text:v1t('页面没有发出这次请求（当前语言缺少说明），请切到简体中文再操作。'), buttons:[read]};
 if (error) return {tone:error.refused ? 'warn' : 'err', tag:error.refused ? v1t('被拦下') : v1t('出错'), detail,
  text:(error.refused ? v1t('请求被拒绝：服务没有接受这一步，原来的记录没有变。') : v1t('这一步没有完成；已保存的内容没有丢。')) + v1t('原因代码在技术细节里，不会自动重发。'), buttons:[read]};
 // A timeout or I/O failure after the run was accepted is an unknown outcome (DESIGN 8.0), never "blocked" -- until a
 // read-only inspect of that same request says it is still intent-recorded, i.e. it stopped before the model call.
 const settled = job?.status === 'intent-recorded' && !!job.request_sha256 && wikiS3Req.notRun.get(rt.ref) === job.request_sha256
  // A submission_error without its request_sha256 cannot be matched, so it is not released (review P2-5).
  && (!view.submission_error || view.submission_error.request_sha256 === job.request_sha256);
 if (view.submission_error && !settled && /deadline-or-io-failed$/.test(String(view.submission_error.code || ''))) return {tone:'warn', tag:v1t('结果未知'), detail,
  text:v1t('上次生成的结果还不清楚：模型可能已经调用过。原请求已保留，不会自动重发；先只读核对'), buttons:[...(job?.request_sha256 ? [inspect] : []), read]};
 if (view.submission_error && !settled) return {tone:'warn', tag:v1t('被拦下'), detail, text:v1t('上次生成没有完成，原因代码在技术细节里。原记录保留，不会自动重试'), buttons:[read]};
 if (job?.status === 'intent-recorded') return {tone:'wait', tag:v1t('等你授权'), detail,
  text:settled && view.submission_error ? v1t('只读核对确认：上次在调用模型之前就停了，没有执行。要生成计划，请重新看过授权并勾选确认') : v1t('请求已保存，还没有调用模型。看过下面的授权，确认后才生成计划'),
  buttons:[read], grant:{gate:gate || (wikiS3ReqTicked(job) ? '' : v1t('请先勾选确认'))}};
 return {tone:'plain', tag:v1t('还没请求'), detail, text:v1t('你选的方向已保存。可以请求生成研究计划'), buttons:[{label:v1t('请求生成计划'), act:'prepare', primary:true, gate}, read]};
}
function wikiS3RequestMarkup(view) {
 const row = wikiS3RequestLine(view);
 if (!row) return '';
 const buttons = row.buttons.map(button => {
  const off = button.gate ? button.gate : '';
  return `<span><button type="button" class="hs-button${button.primary ? ' hs-button-primary' : ''}" data-v1-write data-s3-plan="${button.act}" ${off ? 'disabled' : ''}>${wikiS3Escape(button.label)}</button>${off ? `<small class="wiki-s2-reason">${wikiS3Escape(off)}</small>` : ''}</span>`;
 }).join('');
 const grant = row.grant ? `<section class="ws-grant" data-s3-plan-grant><span class="ws-label">${v1t('授权：生成研究计划')}</span>
  <p><b>${v1t('会做：')}</b>${v1t('按你选的方向调用一次模型，生成研究计划和评审，保存到这个课题。')}<b>${v1t('不会做：')}</b>${v1t('不检索、不读新的来源、不启动实验；失败不会自动重试。')}</p>
  <p class="wiki-s1-muted">${v1t('额度：这一步调用一次模型；规划的调用和时长上限后台没有返回给页面。')}</p>
  <p class="wiki-s1-muted">${v1t('授权理由：现在的规划接口没有理由这一项，页面不收集。')}</p>
  <label class="ws-check"><input type="checkbox" data-s3-plan-check ${wikiS3ReqTicked(wikiS3ReqState(view).job) ? 'checked' : ''}> ${v1t('我确认只授权这一次、这一件事')}</label>
  <span><button type="button" class="hs-button hs-button-primary" data-v1-write data-s3-plan="run" ${row.grant.gate ? 'disabled' : ''}>${v1t('确认生成计划')}</button>${row.grant.gate ? `<small class="wiki-s2-reason">${wikiS3Escape(row.grant.gate)}</small>` : ''}</span></section>` : '';
 const recoverConfirm = row.recoverConfirm ? `<label class="ws-check" data-s3-plan-recover><input type="checkbox" data-s3-plan-recover-check ${wikiS3ReqRecoverTicked(wikiS3ReqState(view).job) ? 'checked' : ''}> ${v1t('我确认：只把已经保存的结果挂上，不会重新生成，也不会再调用模型')}</label>` : '';
 const failure = row.tag === v1t('规划失败') && wikiS3Req.showFailure ? `<details class="wiki-s2-tech" open data-s3-plan-failure><summary>${v1t('失败记录（原样）')}</summary><pre>${wikiS3Escape(JSON.stringify(wikiS3ReqState(view).job, null, 2))}</pre></details>` : '';
 const detail = row.detail?.length ? `<details class="wiki-s2-tech"><summary>${v1t('技术细节')}</summary>${row.detail.map(code => `<code>${wikiS3Escape(code)}</code>`).join(' ')}</details>` : '';
 return `<hr><div class="wiki-s2-conn-row" data-tone="${row.tone}" data-s3-plan-row><span class="wiki-s2-st" data-tone="${row.tone}">${wikiS3Escape(row.tag)}</span><p>${wikiS3Escape(row.text)}</p><div class="wiki-s2-actions">${buttons}</div></div>${recoverConfirm}${grant}${failure}${detail}`;
}
async function wikiS3PlanAction(app, act) {
 const trigger = (typeof v1Trigger === 'function' ? v1Trigger() : null);
 const basis = v93Identity(), view = basis && v93Matches(v93.basis, basis) ? v93.view : null;
 if (!view || wikiS3Req.busy.has(basis.project_ref)) return;
 if (act === 'read') { wikiS3Req.error = null; wikiS3Req.inspected = null; return v93ReadSaved(app, basis); } // the re-read shows the saved state
 if (act === 'failure') { wikiS3Req.showFailure = !wikiS3Req.showFailure; return livePaint(); }
 // Check the gate again right before sending (review P2-1): the button may have been drawn before the state changed.
 const row = wikiS3RequestLine(view);
 const offered = row?.buttons.find(button => button.act === act);
 if (act === 'run' ? !(row?.tag === v1t('等你授权') && row.grant && !row.grant.gate) : !offered || offered.gate) return;
 const ref = basis.project_ref, epoch = rt.epoch, job = wikiS3ReqState(view).job;
 const request = {...view.default_request};
 const body = act === 'prepare' ? request : act === 'run' ? {...request, request_sha256:job?.request_sha256, confirmed:true} : {...request, request_sha256:job?.request_sha256};
 if (act !== 'prepare' && !body.request_sha256) return;
 if (typeof v1Precheck === 'function' && v1Precheck(projectPath(ref, 'stage3/planning/' + act), trigger)) return;
 wikiS3Req.busy.set(ref, act); wikiS3Req.error = null; livePaint();
 try {
  const answer = await liveRequest(projectPath(ref, 'stage3/planning/' + act), body, trigger);
  if (epoch !== rt.epoch || ref !== rt.ref) return;
  const returned = answer?.kind === 'ProjectStage3PlanningSubmission' ? answer.job : answer;
  if (!returned || returned.project_ref !== ref || returned.key !== request.key) throw Error('stage3-planning-receipt-differs');
  if (act === 'inspect' || act === 'recover') wikiS3Req.inspected = returned;
  if (act === 'inspect') wikiS3Req.unknown.delete(ref); // the read-only check answered
  if (act === 'inspect' && returned.status === 'intent-recorded' && returned.request_sha256) wikiS3Req.notRun.set(ref, returned.request_sha256);
  else if (act === 'inspect') wikiS3Req.notRun.delete(ref);
  if (act === 'run') wikiS3Req.notRun.delete(ref);
  wikiS3Req.check = null; wikiS3Req.recoverCheck = null;
 } catch (error) {
  const code = String(error.message || error), refused = Number.isInteger(error.status) && error.status >= 400 && error.status < 500;
  // A run without a clear refusal may have reached the model: unknown outcome, the tick is cleared, no resend.
  if (act === 'recover') wikiS3Req.recoverCheck = null;
  if (act === 'run') { wikiS3Req.check = null; wikiS3Req.notRun.delete(ref); if (!refused) wikiS3Req.unknown.set(ref, {sha:body.request_sha256, code}); }
  if (epoch !== rt.epoch || ref !== rt.ref) return;
  if (!(act === 'run' && !refused)) wikiS3Req.error = {code, refused, v1Refused:!!error.v1Refused};
 } finally {
  wikiS3Req.busy.delete(ref);
 }
 // Every outcome is followed by a read-only re-read of the saved state.
 if (epoch === rt.epoch && ref === rt.ref) await v93ReadSaved(app, basis, true); // forced (review P2-5): an in-flight read must not swallow it
}
document.addEventListener('click', event => {
 const button = event.target.closest?.('[data-s3-plan]');
 if (!button || button.disabled) return;
 const app = apps.find(item => item.el.contains(button));
 if (!app) return;
 event.preventDefault();
 wikiS3PlanAction(app, button.dataset.s3Plan);
});
document.addEventListener('change', event => {
 if (!event.target.matches?.('[data-s3-plan-check]')) return;
 const basis = v93Identity(), view = basis && v93Matches(v93.basis, basis) ? v93.view : null;
 wikiS3Req.check = event.target.checked ? wikiS3ReqState(view).job?.request_sha256 || null : null;
 livePaint();
});
document.addEventListener('change', event => {
 if (!event.target.matches?.('[data-s3-plan-recover-check]')) return;
 const basis = v93Identity(), view = basis && v93Matches(v93.basis, basis) ? v93.view : null;
 wikiS3Req.recoverCheck = event.target.checked ? wikiS3ReqState(view).job?.request_sha256 || null : null;
 livePaint();
});
