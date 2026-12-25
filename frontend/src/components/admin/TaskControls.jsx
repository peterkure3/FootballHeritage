import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { makeRequest } from "../../utils/api";

const base = "/pipeline/admin-operations";

function useTaskForm(client) {
  const [task, setTask] = useState("daily");
  const [dryRun, setDryRun] = useState(true);
  const [confirmed, setConfirmed] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [receipt, setReceipt] = useState(null);

  async function submit(event) {
    event.preventDefault();
    setPending(true);
    setError("");
    try {
      const result = await makeRequest(`${base}/runs`, {
        method: "POST",
        body: JSON.stringify({
          task,
          dry_run: dryRun,
          request_id: crypto.randomUUID(),
        }),
      });
      setReceipt(result);
      setConfirmed(false);
      await client.invalidateQueries({ queryKey: ["admin-task-runs"] });
    } catch (failure) {
      setError(failure.message);
    } finally {
      setPending(false);
    }
  }

  return {
    task,
    setTask,
    dryRun,
    setDryRun,
    confirmed,
    setConfirmed,
    pending,
    error,
    receipt,
    submit,
  };
}

function TaskForm({ tasks, active, form }) {
  const {
    task,
    setTask,
    dryRun,
    setDryRun,
    confirmed,
    setConfirmed,
    pending,
    submit,
  } = form;
  const selected = tasks.find((item) => item.id === task);
  const buttonLabel = dryRun ? "Run dry run" : "Run task";
  return (
    <form onSubmit={submit}>
      <label htmlFor="admin-operation-task">Task</label>
      <select
        id="admin-operation-task"
        value={task}
        onChange={(event) => {
          setTask(event.target.value);
          setConfirmed(false);
        }}
        disabled={pending || !tasks.length}
      >
        {tasks.map((item) => (
          <option key={item.id} value={item.id}>
            {item.label}
          </option>
        ))}
      </select>
      {selected && <p>{selected.description}</p>}
      <label className="ops-task-check">
        <input
          type="checkbox"
          checked={dryRun}
          disabled={pending}
          onChange={(event) => {
            setDryRun(event.target.checked);
            setConfirmed(false);
          }}
        />
        Dry run
      </label>
      {!dryRun && (
        <label className="ops-task-check">
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          I confirm this task can update data or create model candidates.
        </label>
      )}
      <button
        className="ops-button"
        type="submit"
        disabled={pending || active || !selected || (!dryRun && !confirmed)}
      >
        {pending ? "Submitting task..." : buttonLabel}
      </button>
    </form>
  );
}

function RunRow({ run, label }) {
  return (
    <tr data-run-id={run.id}>
      <td>{label}</td>
      <td>{run.dry_run ? "Dry run" : "Execute"}</td>
      <td>{run.status}</td>
      <td>
        {run.message || "Waiting for worker"}
        <details>
          <summary>View steps</summary>
          <ol>
            {run.steps.map((step) => (
              <li key={step.name}>{step.name}</li>
            ))}
          </ol>
        </details>
      </td>
    </tr>
  );
}

export default function TaskControls() {
  const client = useQueryClient();
  const form = useTaskForm(client);
  const catalog = useQuery({
    queryKey: ["admin-task-catalog"],
    queryFn: ({ signal }) => makeRequest(`${base}/tasks`, { signal }),
    retry: false,
  });
  const history = useQuery({
    queryKey: ["admin-task-runs"],
    queryFn: ({ signal }) => makeRequest(`${base}/runs`, { signal }),
    refetchInterval: 3000,
    retry: false,
  });
  const tasks = catalog.data?.tasks || [];
  const runs = history.data?.runs || [];
  const active = runs.some((run) => ["queued", "running"].includes(run.status));
  const labels = Object.fromEntries(tasks.map((task) => [task.id, task.label]));
  return (
    <section
      className="ops-panel ops-task-controls"
      aria-label="Pipeline and backend actions"
    >
      <header className="ops-panel-heading">
        <div>
          <span className="ops-eyebrow">ADMIN ACTIONS</span>
          <h2>Pipeline and backend tasks</h2>
        </div>
      </header>
      <p>
        Run the scheduled terminal tasks here. Dry runs preview the pipeline
        plan; backend sync previews read the databases without writing.
      </p>
      {catalog.error && (
        <p role="alert">Task catalog unavailable: {catalog.error.message}</p>
      )}
      <TaskForm tasks={tasks} active={active} form={form} />
      {form.error && <p role="alert">{form.error}</p>}
      {form.receipt && <p role="status">Run accepted: {form.receipt.id}</p>}
      {history.error && (
        <p role="alert">Run history unavailable: {history.error.message}</p>
      )}
      <div className="ops-table-scroll">
        <table className="ops-table">
          <caption>Recent task runs</caption>
          <thead>
            <tr>
              <th>Task</th>
              <th>Mode</th>
              <th>Status</th>
              <th>Result</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <RunRow
                key={run.id}
                run={run}
                label={labels[run.task] || run.task}
              />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
