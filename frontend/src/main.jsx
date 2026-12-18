import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import axios from 'axios'
import {
  Activity, ArrowDownToLine, ArrowRight, BarChart3, Check, ChevronRight, Circle, Code2,
  FileCode2, GitBranch, History, LayoutDashboard, Play, Terminal, X,
} from 'lucide-react'
import './styles.css'

const base = import.meta.env.VITE_API_URL || ''
const api = axios.create({ baseURL: `${base}/api` })
const running = ['queued', 'running']
const stages = ['Cloning', 'Indexing', 'Retrieving', 'Analyzing', 'Planning', 'Patching', 'Testing', 'Evaluating']
const label = (value) => value.replaceAll('_', ' ')
const testLabel = (test) => test.exit_code === 5 ? 'no tests found' : label(test.status)
const resultError = (result) => result?.tests?.at(-1)?.exit_code === 5 && !result?.regression && result?.tests?.at(-1)?.status === 'unavailable'
  ? 'Pytest collected no tests in this repository. The proposed patch could not be verified.'
  : result?.error
const repoName = (value) => value.replace('https://github.com/', '').replace(/\.git$/, '')
const errorText = (error) => {
  const detail = error.response?.data?.detail
  return Array.isArray(detail) ? detail.map((item) => item.msg).join(' ') : detail || 'CodePilot’s backend is unavailable.'
}

function Status({ value }) {
  return <span className={`status ${value}`}><Circle size={7} fill="currentColor" />{label(value)}</span>
}

function TaskHistory({ tasks, selected, onSelect }) {
  return <section className="panel history" aria-label="Task history">
    <div className="panel-head"><History size={16} /><h2>Task history</h2><span className="counter">{tasks.length}</span></div>
    {tasks.length ? <ul>{tasks.map((task) => <li key={task.id}>
      <button className={`task-row ${selected === task.id ? 'selected' : ''}`} onClick={() => onSelect(task.id)}>
        <span className="task-repo"><GitBranch size={14} />{repoName(task.repository)}</span>
        <span className="task-bug">{task.bug}</span>
        <Status value={task.status} />
      </button>
    </li>)}</ul> : <p className="empty">Your agent runs will appear here.</p>}
  </section>
}

function Execution({ task, events }) {
  const executionStages = events.map((event) => stages.findIndex((stage) => stage.toLowerCase() === event.stage))
  const visited = new Set(executionStages)
  const lastStage = executionStages.findLast((step) => step >= 0)
  const isActive = task && running.includes(task.status)
  const active = isActive ? lastStage : undefined
  const lastTest = task?.result?.tests?.at(-1)
  let failedStage
  if (task?.status === 'failed') {
    failedStage = lastStage
    if (lastTest && stages[lastStage] === 'Evaluating') {
      failedStage = stages.indexOf(lastTest.status === 'invalid_patch' ? 'Patching' : 'Testing')
    }
  }
  const attempt = events.filter((event) => event.stage === 'patching').length
  return <section className="panel execution">
    <div className="panel-head"><Activity size={16} /><h2>Agent execution</h2>
      {isActive && attempt > 0 && <span className="counter">Attempt {attempt}</span>}
      <Status value={task?.status || 'idle'} /></div>
    <ol className="stages">{stages.map((stage, index) => <li key={stage} className={index === failedStage ? 'failed-stage' : visited.has(index) ? 'reached' : ''}
      aria-current={index === active ? 'step' : undefined}>
      <span>{index === failedStage ? <X size={13} aria-label="Failed" /> : visited.has(index) && index !== active ? <Check size={13} /> : <Circle size={8} />}</span>{stage}
    </li>)}</ol>
    <div className="console" aria-label="Execution log">
      <div className="console-head"><Terminal size={13} /> Execution log</div>
      {events.length ? <ul>{events.map((event) => <li key={event.id}>
        <time>{new Date(event.created_at).toLocaleTimeString()}</time><span>{event.stage === 'failed' ? resultError(task?.result) || event.message : event.message}</span>
      </li>)}</ul> : <p>Waiting for a task.</p>}
    </div>
  </section>
}

function Results({ task, onReview, reviewing }) {
  const result = task?.result
  if (!result) return null
  const diff = result.patch?.trimEnd().split('\n') || []
  const error = resultError(result)
  return <section className="panel results">
    <div className="panel-head"><FileCode2 size={16} /><h2>Results</h2><Status value={task.status} /></div>
    <div className="result-content">
      {error && <p className="alert" role="status">{error}</p>}
      {result.push_error && <p className="alert" role="status">{result.push_error} You can still review and download the patch.</p>}
      {result.push_url && <a className="secondary" href={result.push_url}>View branch on GitHub <ArrowRight size={15} /></a>}
      {result.clarification && <p className="clarification" role="status">{result.clarification}</p>}
      <div className="result-meta">{task.duration != null && <span>{task.duration.toFixed(1)} seconds</span>}
        {result.attempt != null && <span>{result.attempt} {result.attempt === 1 ? 'attempt' : 'attempts'}</span>}</div>
      {result.root_cause && <><h3>{task.status === 'no_finding' ? 'Review findings' : 'Root cause'}</h3><p>{result.root_cause}</p></>}
      {!!result.plan?.length && <><h3>Proposed fix</h3><ol className="list-decimal pl-5">{result.plan.map((step, index) => <li key={index}>{step}</li>)}</ol></>}
      {!!result.files?.length && <details><summary>Repository files</summary><ul className="file-list">
        {result.files.map((file) => <li key={file}>{file}</li>)}
      </ul></details>}
      {!!result.modified_files?.length && <><h3>Modified files</h3><ul className="file-list">
        {result.modified_files.map((file) => <li key={file}>{file}</li>)}
      </ul></>}
      {!!diff.length && <><h3>Git diff</h3><pre className="diff" tabIndex={0}>{diff.map((line, index) =>
        <span key={index} className={line.startsWith('+') ? 'added' : line.startsWith('-') ? 'removed' : line.startsWith('@@') ? 'hunk' : ''}>{line}{'\n'}</span>,
      )}</pre></>}
      {!!result.tests?.length && <><h3>Test results</h3>{result.tests.map((test, index) => <details key={test.attempt} open={index === result.tests.length - 1}>
        <summary>Attempt {test.attempt} · {testLabel(test)}{test.exit_code != null ? ` · exit ${test.exit_code}` : ''}</summary>
        <pre className="test-output">{test.output}</pre>
      </details>)}</>}
      {result.regression && <details><summary>Generated regression test and original result</summary>
        <pre className="test-output">{result.regression}</pre><pre className="test-output">{result.baseline_output}</pre>
      </details>}
      {task.status === 'awaiting_review' && <div className="actions">
        <button className="primary" disabled={reviewing} onClick={() => onReview('approved')}><Check size={16} />Approve</button>
        <button className="secondary" disabled={reviewing} onClick={() => onReview('rejected')}><X size={16} />Reject</button>
      </div>}
      {['approved', 'pushed'].includes(task.status) && <a className="primary download" href={`${base}/api/tasks/${task.id}/patch`}><ArrowDownToLine size={16} />Download patch</a>}
    </div>
  </section>
}

function Evaluation() {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    api.get('/evaluation').then(({ data }) => setRuns(data.runs)).catch((failure) => setError(errorText(failure)))
  }, [])
  return <section className="panel evaluation">
    <div className="panel-head"><BarChart3 size={16} /><h2>Benchmark results</h2></div>
    {error ? <p className="empty alert" role="alert">{error}</p> : !runs ? <p className="empty">Loading runs…</p> : !runs.length ? <p className="empty">No benchmark runs recorded.</p> : <div className="benchmarks">
      {runs.map((run) => <article className="benchmark" key={run.mode}>
        <h3>{run.name}</h3><span className="muted">{run.scenarios} scenarios</span>
        <div className="bar-label"><span>Resolution rate</span><strong>{run.success_rate}%</strong></div>
        <meter value={run.success_rate} max={100} aria-label="Resolution rate" />
        <div className="bar-label"><span>Final test pass rate</span><strong>{run.test_pass_rate}%</strong></div>
        <meter value={run.test_pass_rate} max={100} aria-label="Final test pass rate" />
        <dl><dt>Average attempts</dt><dd>{run.average_attempts}</dd><dt>Average time</dt><dd>{run.average_seconds}s</dd>
          <dt>Failed tasks</dt><dd>{run.failed_tasks}</dd><dt>Model tokens</dt><dd>{run.total_tokens ?? 'Unavailable'}</dd></dl>
      </article>)}
    </div>}
  </section>
}

function App() {
  const [page, setPage] = useState('workspace')
  const [repository, setRepository] = useState('')
  const [bug, setBug] = useState('')
  const [autoPush, setAutoPush] = useState(false)
  const [selected, setSelected] = useState('')
  const [tasks, setTasks] = useState([])
  const [task, setTask] = useState(null)
  const [events, setEvents] = useState([])
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [reviewing, setReviewing] = useState(false)

  const loadHistory = async () => setTasks((await api.get('/tasks')).data)
  useEffect(() => { loadHistory().catch((failure) => setError(errorText(failure))) }, [])

  useEffect(() => {
    if (!selected) return undefined
    let current = true
    const fail = (failure) => { if (current) setError(errorText(failure)) }
    const loadTask = () => api.get(`/tasks/${selected}`).then(({ data }) => { if (current) setTask(data) }).catch(fail)
    loadTask()
    const source = new EventSource(`${base}/api/tasks/${selected}/events`)
    source.onmessage = ({ data }) => {
      const event = JSON.parse(data)
      setEvents((items) => items.some((item) => item.id === event.id) ? items : [...items, event])
      if (event.stage === 'cloning') loadTask()
    }
    source.addEventListener('done', () => {
      source.close()
      loadTask()
      loadHistory().catch(fail)
    })
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) fail(new Error('Event stream closed.'))
    }
    return () => { current = false; source.close() }
  }, [selected])

  function select(id) {
    setPage('workspace')
    if (id !== selected) {
      setSelected(id)
      setTask(null)
      setEvents([])
      setError('')
    }
  }

  async function start(event) {
    event.preventDefault()
    setError('')
    setPending(true)
    try {
      const { data } = await api.post('/tasks', { repository, bug, auto_push: autoPush })
      setAutoPush(false)
      select(data.id)
      await loadHistory()
    } catch (failure) { setError(errorText(failure)) }
    finally { setPending(false) }
  }

  async function review(decision) {
    setReviewing(true)
    setError('')
    try {
      const { data } = await api.post(`/tasks/${task.id}/review`, { decision })
      setTask((previous) => previous?.id === data.id ? data : previous)
      await loadHistory()
    } catch (failure) { setError(errorText(failure)) }
    finally { setReviewing(false) }
  }

  return <div className="shell">
    <aside className="sidebar">
      <a className="brand" href="/" aria-label="CodePilot home"><span><Code2 size={19} strokeWidth={2.5} /></span>CodePilot</a>
      <nav aria-label="Main navigation">
        <button className={page === 'workspace' ? 'nav-active' : ''} aria-current={page === 'workspace' ? 'page' : undefined} onClick={() => setPage('workspace')}><LayoutDashboard size={16} />Workspace<ChevronRight size={13} /></button>
        <button className={page === 'evaluation' ? 'nav-active' : ''} aria-current={page === 'evaluation' ? 'page' : undefined} onClick={() => setPage('evaluation')}><BarChart3 size={16} />Evaluation<ChevronRight size={13} /></button>
      </nav>
    </aside>
    <main className="workspace">
      <header className="breadcrumb"><Code2 size={15} />CodePilot<ChevronRight size={13} /><strong>{page === 'workspace' ? 'Workspace' : 'Evaluation'}</strong></header>
      <div className="canvas">
        {page === 'evaluation' ? <><header className="title"><h1>Evaluation</h1><p>Review recorded results from the Python bug-fixing benchmark.</p></header><Evaluation /></> : <>
          <header className="title"><h1>Agent workspace</h1><p>Investigate Python or JavaScript code, test a fix, and review the patch.</p></header>
          {error && <p className="alert page-alert" role="alert">{error}</p>}
          <div className="workspace-grid">
            <section className="panel new-task">
              <div className="panel-head"><GitBranch size={16} /><h2>New task</h2></div>
              <form onSubmit={start}>
                <label htmlFor="repository">GitHub repository</label>
                <input id="repository" type="url" value={repository} onChange={(event) => setRepository(event.target.value)} placeholder="https://github.com/owner/repo" required maxLength={200} />
                <label htmlFor="bug">Bug description</label>
                <textarea id="bug" value={bug} onChange={(event) => setBug(event.target.value)} placeholder="Include the file or feature, what happens, and what you expected." required minLength={10} maxLength={2500} rows={5} />
                {import.meta.env.VITE_CODESPACES === 'true' ? (
                  <p className="muted">Private workspace · Approve a verified fix to download its patch.</p>
                ) : <label className="push-option">
                  <input type="checkbox" checked={autoPush} onChange={(event) => setAutoPush(event.target.checked)} />
                  Push the fix to a new GitHub branch if tests pass
                </label>}
                <div className="form-footer"><button className="primary" type="submit" disabled={pending}><Play size={15} />{pending ? 'Starting…' : 'Start agent'}<ArrowRight size={15} /></button></div>
              </form>
            </section>
            <TaskHistory tasks={tasks} selected={selected} onSelect={select} />
          </div>
          <Execution task={task} events={events} />
          <Results task={task} onReview={review} reviewing={reviewing} />
        </>}
      </div>
    </main>
  </div>
}

createRoot(document.getElementById('root')).render(<App />)
