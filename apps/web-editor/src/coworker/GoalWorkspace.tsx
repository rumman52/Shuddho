import { useWorkspaceAccess } from "./workspaceAccess";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { CoworkerClient, WorkspaceError, type PersonalGoal, type PersonalSuggestion, type PersonalSuggestionPreferences, type ProjectRecord, type ProjectDetail, type SourceDocument } from "./client";

const errorMessage = (error: unknown) => error instanceof Error ? error.message : "This goal action could not finish.";

function lines(value: string) {
  return value.split("\n").map(item => item.trim()).filter(Boolean).slice(0, 10);
}

export default function GoalWorkspace({ client, openAgent, openAutomations }: { client: CoworkerClient; openAgent: () => void; openAutomations: () => void }) {
  const { canStartWork } = useWorkspaceAccess();
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [goals, setGoals] = useState<PersonalGoal[]>([]);
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [projectId, setProjectId] = useState("");
  const [projectDetail, setProjectDetail] = useState<ProjectDetail | null>(null);
  const [documents, setDocuments] = useState<SourceDocument[]>([]);
  const [authorizedDocumentIds, setAuthorizedDocumentIds] = useState<string[]>([]);
  const [documentError, setDocumentError] = useState("");
  const [approvedGoalSnapshot, setApprovedGoalSnapshot] = useState<string | null>(null);
  const [suggestionPreferences, setSuggestionPreferences] = useState<PersonalSuggestionPreferences | null>(null);
  const [suggestions, setSuggestions] = useState<PersonalSuggestion[]>([]);
  const [suggestionRankingMode, setSuggestionRankingMode] = useState<"deterministic" | "model">("deterministic");
  const [selected, setSelected] = useState("");
  const [objective, setObjective] = useState("");
  const [criteria, setCriteria] = useState("");
  const [constraints, setConstraints] = useState("");
  const [timezone, setTimezone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  const eventTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const [deadline, setDeadline] = useState("");
  const [maxRuns, setMaxRuns] = useState(20);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const createKey = useRef("");
  // A retry after an uncertain response must recover the original admission.
  // A later intentional run, or a different goal revision, must have a new key.
  const runRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  const runInFlight = useRef(false);

  const current = goals.find(goal => goal.id === selected) ?? null;
  const projectDocuments = (projectDetail?.id === projectId ? projectDetail.resources : [])
    .filter(resource => resource.resource_type === "document"
      && documents.some(doc => doc.id === resource.resource_id && doc.state === "uploaded"));
  const goalSnapshot = JSON.stringify([objective, criteria, constraints, timezone, deadline,
    maxRuns, projectId, authorizedDocumentIds]);
  const documentsApproved = authorizedDocumentIds.length === 0 || approvedGoalSnapshot === goalSnapshot;

  useEffect(() => {
    const controller = new AbortController();
    const preferences = client.personalSuggestionPreferences(controller.signal).catch(error => {
      if (error instanceof WorkspaceError && error.status === 404) {
        return {
          available: false, enabled: false, delivery_available: false, delivery_enabled: false,
          event_delivery_available: false, event_delivery_enabled: false, event_timezone: "UTC",
          model_relevance_available: false, dismissed_count: 0,
        };
      }
      throw error;
    });
    const suggestionList = client.personalSuggestions(controller.signal).catch(error => {
      if (error instanceof WorkspaceError && error.status === 404) {
        return { available: false, enabled: false, suggestions: [] as PersonalSuggestion[] };
      }
      throw error;
    });
    Promise.all([
      client.goals(controller.signal),
      preferences,
      suggestionList,
    ]).then(([goalResult, preferenceResult, suggestionResult]) => {
      setEnabled(goalResult.enabled);
      setGoals(goalResult.goals);
      setSuggestionPreferences(preferenceResult);
      setSuggestions(suggestionResult.suggestions);
      setSuggestionRankingMode("deterministic");
      setSelected(value => goalResult.goals.some(goal => goal.id === value) ? value : goalResult.goals[0]?.id ?? "");
    }).catch(error => { if (!controller.signal.aborted) setError(errorMessage(error)); });
    return () => controller.abort();
  }, [client]);

  useEffect(() => {
    // Legacy goal-only clients and their tests do not provide project methods.
    // Project document selection is an optional extension, not a goal prerequisite.
    if (typeof client.projects !== "function" || typeof client.documents !== "function") return;
    const controller = new AbortController();
    Promise.all([client.projects(controller.signal), client.documents(controller.signal)])
      .then(([projectResult, documentResult]) => {
        if (controller.signal.aborted) return;
        setProjects(projectResult.items);
        setDocuments(documentResult.documents);
      })
      .catch(error => { if (!controller.signal.aborted) setDocumentError(errorMessage(error)); });
    return () => controller.abort();
  }, [client]);

  useEffect(() => {
    if (!projectId) { setProjectDetail(null); return; }
    const controller = new AbortController();
    client.project(projectId, controller.signal)
      .then(detail => { if (!controller.signal.aborted) setProjectDetail(detail); })
      .catch(error => { if (!controller.signal.aborted) { setProjectDetail(null); setDocumentError(errorMessage(error)); } });
    return () => controller.abort();
  }, [client, projectId]);

  function replaceGoal(next: PersonalGoal) {
    setGoals(previous => [next, ...previous.filter(goal => goal.id !== next.id)].sort((a, b) => b.updated_at.localeCompare(a.updated_at)));
    setSelected(next.id);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!canStartWork) return;
    if (busy) return;
    if (!createKey.current) createKey.current = crypto.randomUUID();
    setBusy("create"); setError(""); setNotice("");
    try {
      if (!documentsApproved || authorizedDocumentIds.some(id => !projectDocuments.some(doc => doc.resource_id === id))) {
        throw new Error("Review and approve currently linked project documents before creating this goal.");
      }
      const next = await client.createGoal({
        objective, success_criteria: lines(criteria), constraints: lines(constraints),
        deadline_at: deadline ? new Date(deadline).toISOString() : null, timezone,
        project_id: projectId || null, state: "active",
        milestones: [], budget: { max_runs: maxRuns, max_planner_tokens: null },
        authorized_resources: authorizedDocumentIds.map(reference => ({ kind: "document", reference })),
        next_review_at: null,
      }, createKey.current);
      replaceGoal(next);
      setObjective(""); setCriteria(""); setConstraints(""); setDeadline(""); setMaxRuns(20);
      setAuthorizedDocumentIds([]); setApprovedGoalSnapshot(null); setProjectId("");
      createKey.current = "";
      setNotice("Goal created. It will only do work when a bounded run or future automation wakes it.");
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(""); }
  }

  async function transition(action: "pause" | "resume" | "cancel") {
    if (!canStartWork && action === "resume") return;
    if (!current || busy) return;
    setBusy(action); setError(""); setNotice("");
    try { replaceGoal(await client.transitionGoal(current.id, current.revision, action)); }
    catch (error) { setError(errorMessage(error)); }
    finally { setBusy(""); }
  }

  async function runNow() {
    if (!canStartWork) return;
    if (!current || current.state !== "active" || busy || runInFlight.current) return;
    const goalId = current.id;
    const goalRevision = current.revision;
    const language = "en";
    const fingerprint = JSON.stringify([goalId, goalRevision, language]);
    if (runRequest.current?.fingerprint !== fingerprint)
      runRequest.current = { fingerprint, key: crypto.randomUUID() };
    const requestKey = runRequest.current.key;
    // Synchronous fence against a second click before React commits busy state.
    runInFlight.current = true;
    setBusy("run"); setError(""); setNotice("");
    try {
      const run = await client.runGoal(goalId, goalRevision, language, requestKey);
      // Admission is now confirmed. Even if the follow-up goal refresh fails,
      // the next intentional click must not replay this accepted request.
      if (runRequest.current?.key === requestKey) runRequest.current = null;
      replaceGoal(await client.goal(goalId));
      setNotice(`Bounded run ${run.id.slice(0, 8)} started from goal revision ${run.persistent_goal_revision}. You can inspect it in Agent.`);
    } catch (error) { setError(errorMessage(error)); }
    finally { runInFlight.current = false; setBusy(""); }
  }

  async function setSuggestionsEnabled(next: boolean) {
    if (!canStartWork && next) return;
    if (busy) return;
    setBusy("suggestion-preferences"); setError(""); setNotice("");
    try {
      const deliveryEnabled = next ? Boolean(suggestionPreferences?.delivery_enabled) : false;
      const saved = await client.savePersonalSuggestionPreferences(
        next,
        deliveryEnabled,
        next && deliveryEnabled ? Boolean(suggestionPreferences?.event_delivery_enabled) : false,
        suggestionPreferences?.event_timezone ?? eventTimezone,
      );
      setSuggestionPreferences(saved);
      const refreshed = await client.personalSuggestions();
      setSuggestions(refreshed.suggestions);
      setSuggestionRankingMode("deterministic");
      setNotice(next
        ? "Goal suggestions are on. They remain review-only until you choose an action."
        : "Goal suggestions are off.");
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(""); }
  }

  async function setSuggestionDeliveryEnabled(next: boolean) {
    if (!canStartWork && next) return;
    if (busy || !suggestionPreferences?.enabled) return;
    setBusy("suggestion-delivery"); setError(""); setNotice("");
    try {
      const saved = await client.savePersonalSuggestionPreferences(
        true,
        next,
        next ? Boolean(suggestionPreferences.event_delivery_enabled) : false,
        suggestionPreferences.event_timezone || eventTimezone,
      );
      setSuggestionPreferences(saved);
      setNotice(next
        ? "Eligible suggestions can now appear in the existing in-app Notifications inbox. Delivery remains review-only."
        : "In-app suggestion delivery is off.");
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(""); }
  }

  async function setSuggestionEventDeliveryEnabled(next: boolean) {
    if (!canStartWork && next) return;
    if (busy || !suggestionPreferences?.enabled || !suggestionPreferences.delivery_enabled) return;
    setBusy("suggestion-event-delivery"); setError(""); setNotice("");
    try {
      const saved = await client.savePersonalSuggestionPreferences(
        true,
        true,
        next,
        eventTimezone,
      );
      setSuggestionPreferences(saved);
      setNotice(next
        ? "Connected-context update notices are on. They remain review-only and do not start work."
        : "Connected-context update notices are off.");
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(""); }
  }

  async function rankSuggestions() {
    if (!canStartWork) return;
    if (busy || !suggestionPreferences?.model_relevance_available || suggestions.length < 2) return;
    setBusy("suggestion-ranking"); setError(""); setNotice("");
    try {
      const ranked = await client.rankPersonalSuggestions();
      setSuggestions(ranked.suggestions);
      setSuggestionRankingMode(ranked.mode);
      setNotice(ranked.mode === "model"
        ? "AI reordered only these existing bounded suggestions for review. It did not create work, change delivery, or add authority."
        : "The deterministic suggestion order is already sufficient.");
    } catch (error) {
      setError(errorMessage(error));
      setNotice("The deterministic suggestion order is unchanged.");
    } finally { setBusy(""); }
  }

  async function dismissSuggestion(item: PersonalSuggestion) {
    if (busy) return;
    setBusy("dismiss:" + item.id); setError(""); setNotice("");
    try {
      await client.dismissPersonalSuggestion(item.id);
      setSuggestions(previous => previous.filter(value => value.id !== item.id));
      setSuggestionPreferences(previous => previous ? { ...previous, dismissed_count: previous.dismissed_count + 1 } : previous);
      setNotice("Suggestion dismissed.");
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(""); }
  }

  function reviewSuggestion(item: PersonalSuggestion) {
    setSelected(item.goal_id);
    if (item.action === "open_automations") {
      openAutomations();
      return;
    }
    setNotice("Goal selected for review. No work was started.");
  }

  async function reviseObjective() {
    if (!canStartWork) return;
    if (!current || busy) return;
    const revised = window.prompt("Revise the goal objective. Existing runs keep their accepted revision.", current.objective)?.trim();
    if (!revised || revised === current.objective) return;
    setBusy("revise"); setError(""); setNotice("");
    try {
      replaceGoal(await client.updateGoal(current.id, current.revision, { objective: revised }));
      setNotice("Goal revision saved. Historical Agent runs were not changed.");
    } catch (error) { setError(errorMessage(error)); }
    finally { setBusy(""); }
  }

  if (enabled === null && !error) return <p className="cw-loading" role="status">Loading persistent goals…</p>;

  return <section className="cw-agent cw-goals" aria-label="Persistent goals">
    <div className="cw-action-intro">
      <span className="cw-eyebrow">Personal agent · PA-01</span>
      <h2>Goals persist. Runs stay bounded.</h2>
      <p>A goal can live for days or weeks. Each execution remains a finite Agent run tied to the exact goal revision it accepted.</p>
    </div>
    {error && <p className="cw-error" role="alert">{error}</p>}
    {notice && <p className="cw-notice" role="status">{notice} {notice.includes("Bounded run") && <button type="button" className="cw-text-button" onClick={openAgent}>Open Agent</button>}</p>}
    {enabled === false ? <div className="cw-agent-run"><strong>Persistent goals are disabled.</strong><p className="cw-fineprint">The production-safe default is off until migrations, CI and controlled staging are verified.</p></div> :
    <div className="cw-layout">
      <section className="cw-compose">
        <div className="cw-card-title"><span className="cw-step-number">01</span><div><h2>Create a persistent goal</h2><p>Describe the outcome, not an endless chat session.</p></div></div>
        <form onSubmit={create}>
          <label>Objective<textarea rows={4} minLength={3} maxLength={4000} required value={objective} onChange={event => { setObjective(event.target.value); createKey.current = ""; }} placeholder="Prepare for my final exams over the next three weeks." /></label>
          <label>Success criteria <small>One per line</small><textarea rows={3} maxLength={5000} value={criteria} onChange={event => { setCriteria(event.target.value); createKey.current = ""; }} /></label>
          <label>Constraints <small>One per line</small><textarea rows={3} maxLength={5000} value={constraints} onChange={event => { setConstraints(event.target.value); createKey.current = ""; }} /></label>
          <label>Timezone<input value={timezone} maxLength={64} required onChange={event => { setTimezone(event.target.value); createKey.current = ""; }} /></label>
          <label>Deadline (optional)<input type="datetime-local" value={deadline} onChange={event => { setDeadline(event.target.value); createKey.current = ""; }} /></label>
          <label>Maximum bounded runs<input type="number" min={1} max={1000} value={maxRuns} onChange={event => { setMaxRuns(Number(event.target.value)); createKey.current = ""; }} /></label>
          <fieldset><legend>Project documents (optional)</legend>
            <p className="cw-fineprint">Select documents already linked to an owned project. This grants read context only for these document IDs; scheduling requires separate approval.</p>
            <label>Source project<select value={projectId} onChange={event => {
              setProjectId(event.target.value); setProjectDetail(null); setAuthorizedDocumentIds([]);
              setApprovedGoalSnapshot(null); createKey.current = "";
            }}>
              <option value="">No project documents</option>
              {projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select></label>
            {documentError && <p className="cw-fineprint">Document selection unavailable: {documentError}</p>}
            {projectId && <div className="cw-agent-meta">{projectDocuments.length === 0
              ? <span>No uploaded documents currently linked to this project.</span>
              : projectDocuments.map(doc => <label key={doc.resource_id}><input type="checkbox"
                  checked={authorizedDocumentIds.includes(doc.resource_id)}
                  disabled={Boolean(busy) || (authorizedDocumentIds.length >= 5 && !authorizedDocumentIds.includes(doc.resource_id))}
                  onChange={event => {
                    setAuthorizedDocumentIds(previous => event.target.checked
                      ? [...previous, doc.resource_id].slice(0, 5)
                      : previous.filter(id => id !== doc.resource_id));
                    setApprovedGoalSnapshot(null); createKey.current = "";
                  }} /> {doc.title}</label>)}</div>}
            {authorizedDocumentIds.length > 0 && <>
              <p className="cw-fineprint">{authorizedDocumentIds.length} approved source candidate(s) · maximum five.</p>
              <label><input type="checkbox" checked={documentsApproved}
                onChange={event => setApprovedGoalSnapshot(event.target.checked ? goalSnapshot : null)} />
                I approve this exact goal and document read scope.</label>
            </>}
          </fieldset>
          <button className="cw-primary" type="submit" disabled={!canStartWork || Boolean(busy) || !objective.trim() || !documentsApproved}>{busy === "create" ? "Creating…" : "Create goal"}<span aria-hidden="true">↗</span></button>
          <p className="cw-fineprint">Creating a goal does not send email, mutate calendars, connect accounts or grant provider permissions.</p>
        </form>
      </section>
      <div className="cw-output-column">
        {suggestionPreferences?.available && <section className="cw-agent-run" aria-label="Goal suggestions">
          <span className="cw-eyebrow">Personal agent · PA-10 preview</span>
          <h2>Quiet goal suggestions</h2>
          <label><input type="checkbox" checked={suggestionPreferences.enabled} disabled={Boolean(busy) || !canStartWork && !suggestionPreferences.enabled}
            onChange={event => void setSuggestionsEnabled(event.target.checked)} /> Show deterministic suggestions from my owned goal timing and authorized-resource metadata</label>
          <p className="cw-fineprint">Off by default. Previewing a suggestion does not start runs, create automations, contact providers, or grant delivery authority. No model call is used.</p>
          <label><input type="checkbox"
            checked={suggestionPreferences.delivery_enabled}
            disabled={Boolean(busy) || !canStartWork && !suggestionPreferences.delivery_enabled || !suggestionPreferences.enabled || !suggestionPreferences.delivery_available}
            onChange={event => void setSuggestionDeliveryEnabled(event.target.checked)} /> Deliver eligible deterministic suggestions to my existing in-app Notifications inbox</label>
          <p className="cw-fineprint">{suggestionPreferences.delivery_available
            ? "Delivery has a separate opt-in, uses the goal timezone with 22:00–07:00 quiet hours, and never starts work by itself."
            : "In-app suggestion delivery is unavailable until the existing Automations/Notifications capability is enabled."}</p>
          <label><input type="checkbox"
            checked={suggestionPreferences.event_delivery_enabled}
            disabled={Boolean(busy) || !canStartWork && !suggestionPreferences.event_delivery_enabled || !suggestionPreferences.enabled || !suggestionPreferences.delivery_enabled || !suggestionPreferences.event_delivery_available}
            onChange={event => void setSuggestionEventDeliveryEnabled(event.target.checked)} /> Notify me in Shuddho when a subscribed connected email or calendar source reports an update</label>
          <p className="cw-fineprint">{suggestionPreferences.event_delivery_available
            ? `Separate opt-in. Update notices are coalesced, use 22:00–07:00 quiet hours in ${suggestionPreferences.event_timezone || eventTimezone}, and never inspect connected message/calendar bodies for relevance or start work.`
            : "Connected-context update notices require the existing connected-reads capability."}</p>
          {suggestionPreferences.enabled && suggestions.length > 1 && <div className="cw-proposal-controls"><div>
            <button type="button" className="cw-secondary"
              disabled={!canStartWork || Boolean(busy) || !suggestionPreferences.model_relevance_available}
              onClick={() => void rankSuggestions()}>
              {busy === "suggestion-ranking" ? "Ranking…" : "Rank these suggestions with AI"}
            </button>
            <span className="cw-fineprint">{suggestionPreferences.model_relevance_available
              ? `Explicit review only · current order: ${suggestionRankingMode === "model" ? "AI-ranked" : "deterministic"} · the candidate set and delivery state cannot change.`
              : "AI ranking is unavailable until its separately reviewed model-relevance gate is enabled."}</span>
          </div></div>}
          {suggestionPreferences.enabled && (suggestions.length === 0
            ? <p className="cw-fineprint">No relevant bounded suggestion right now.</p>
            : <div className="cw-proposals">{suggestions.map(item => <div key={item.id} className="cw-agent-run">
                <strong>{goals.find(goal => goal.id === item.goal_id)?.objective ?? "Owned goal"}</strong>
                <p>{item.reason}</p>
                <div className="cw-agent-meta"><span>Goal revision {item.goal_revision}</span>{item.due_at && <span>Due {new Date(item.due_at).toLocaleString()}</span>}{item.context_resource_count > 0 && <span>{item.context_resource_count} authorized resource{item.context_resource_count === 1 ? "" : "s"}</span>}</div>
                <div className="cw-proposal-controls"><div>
                  <button type="button" className="cw-secondary" disabled={Boolean(busy)} onClick={() => reviewSuggestion(item)}>{item.action === "open_automations" ? "Review automations" : "Review goal"}</button>
                  <button type="button" className="cw-text-button" disabled={Boolean(busy)} onClick={() => void dismissSuggestion(item)}>{busy === "dismiss:" + item.id ? "Dismissing…" : "Dismiss"}</button>
                </div></div>
              </div>)}</div>)}
        </section>}
        {goals.length === 0 ? <section className="cw-empty"><span className="cw-empty-mark" aria-hidden="true">◎</span><span className="cw-eyebrow">Persistent goals</span><h2>No active goal yet.</h2><p>Create one to preserve an objective across bounded Agent runs.</p></section> :
        <>
          <div className="cw-history-title"><h2>Saved goals</h2></div>
          <div className="cw-history"><ul>{goals.map(goal => <li key={goal.id}><button type="button" aria-pressed={goal.id === selected} onClick={() => setSelected(goal.id)}><div><strong>{goal.objective}</strong><small>Revision {goal.revision} · {goal.state} · {goal.run_links.length} linked run{goal.run_links.length === 1 ? "" : "s"}</small></div></button></li>)}</ul></div>
          {current && <article className="cw-agent-run">
            <span className="cw-eyebrow">Revision {current.revision}</span>
            <h2>{current.objective}</h2>
            <div className="cw-agent-meta"><span>{current.state}</span><span>{current.timezone}</span><span>{current.budget.max_runs} max runs</span>{current.deadline_at && <span>Due {new Date(current.deadline_at).toLocaleString()}</span>}</div>
            {current.authorized_resources.some(resource => resource.kind === "document") && <p className="cw-fineprint">
              Authorized sources: {current.authorized_resources.filter(resource => resource.kind === "document").map(resource =>
                documents.find(doc => doc.id === resource.reference)?.filename ?? resource.reference).join(", ")}
            </p>}
            {current.success_criteria.length > 0 && <><strong>Success criteria</strong><ul>{current.success_criteria.map(item => <li key={item}>{item}</li>)}</ul></>}
            <div className="cw-proposal-controls"><div>
              <button type="button" className="cw-primary" disabled={!canStartWork || Boolean(busy) || current.state !== "active"} onClick={runNow}>{busy === "run" ? "Starting…" : "Run bounded work now"}</button>
              <button type="button" className="cw-secondary" disabled={!canStartWork || Boolean(busy) || ["cancelled", "archived"].includes(current.state)} onClick={reviseObjective}>Revise</button>
              {current.state === "active" && <button type="button" className="cw-secondary" disabled={Boolean(busy)} onClick={() => transition("pause")}>Pause</button>}
              {current.state === "paused" && <button type="button" className="cw-secondary" disabled={!canStartWork || Boolean(busy)} onClick={() => transition("resume")}>Resume</button>}
              {!["cancelled", "completed", "archived"].includes(current.state) && <button type="button" className="cw-text-button" disabled={Boolean(busy)} onClick={() => transition("cancel")}>Cancel goal</button>}
            </div></div>
            {current.run_links.length > 0 && <div className="cw-proposals"><h3>Bounded run history</h3>{current.run_links.map(run => <p key={run.run_id}><code>{run.run_id.slice(0, 8)}</code> · goal revision {run.goal_revision} · {run.state}</p>)}</div>}
          </article>}
        </>}
      </div>
    </div>}
  </section>;
}
