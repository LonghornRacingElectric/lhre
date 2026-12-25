'use client';

// The access matrix dashboard. The rules are in src/lib/permissions.ts. The server checks
// access.manage on every read and change (src/app/api/admin/access/route.ts).

import { useEffect, useState } from 'react';
import { can, useUser } from '@/lib/useUser';
import { defaultEffect, isLocked, PERMISSIONS, SUBJECT, type Effect, type Permission } from '@/lib/permissions';

interface Row { subject: string; permission: Permission; effect: Effect; changed_by: string; changed_at: string }

const BUILT_IN = ['org', 'team:telemetry'];

export default function AccessPage() {
  const me = useUser();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [added, setAdded] = useState<string[]>([]);
  const [draft, setDraft] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    fetch('/api/admin/access')
      .then(async (r) => (r.ok ? setRows((await r.json()).rows) : setError((await r.json().catch(() => ({}))).error ?? `Error ${r.status}`)))
      .catch((e) => setError(String(e)));
  }, []);

  const subjects = [...new Set([...BUILT_IN, ...(rows ?? []).map((r) => r.subject), ...added])];
  const rowOf = (subject: string, permission: Permission) => rows?.find((r) => r.subject === subject && r.permission === permission);

  async function set(subject: string, permission: Permission, effect: Effect) {
    setError('');
    const r = await fetch('/api/admin/access', {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ subject, permission, effect }),
    });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) return setError(body.error ?? `Error ${r.status}`);
    setRows((old) => [...(old ?? []).filter((x) => x.subject !== subject || x.permission !== permission), body as Row]);
  }

  function add() {
    const subject = draft.trim().toLowerCase();
    if (!SUBJECT.test(subject)) return setError('Write team:<team slug> or user:<GitHub login>.');
    setAdded((old) => [...old, subject]);
    setDraft('');
  }

  if (me && !can(me, 'access.manage')) return <p className="p-6">You need the access.manage permission to see this page.</p>;

  return (
    <div className="mx-auto max-w-6xl p-6 pt-[calc(var(--nav-h,36px)+24px)] text-sm">
      <h1 className="text-xl font-semibold">Viewer access</h1>
      <p className="mt-2 max-w-3xl text-gray-600">
        A person&apos;s own row wins over their teams&apos; rows, and a team row wins over <code>org</code>. If two teams
        disagree, deny wins. <code>inherit</code> passes the decision down. The telemetry team always has
        access.manage. Grafana and the car broker still follow the telemetry team only. A person&apos;s team list is read at
        sign-in and can be up to 24 h old.
      </p>
      {error ? <p className="mt-3 rounded bg-red-50 p-2 text-red-700" role="alert">{error}</p> : null}
      {rows === null ? <p className="mt-4 text-gray-500">{error ? '' : 'Loading…'}</p> : (
        <div className="mt-4 overflow-x-auto">
          <table className="border-collapse">
            <thead>
              <tr>
                <th className="p-2 text-left">Subject</th>
                {PERMISSIONS.map((p) => <th key={p} className="p-2 text-left font-mono font-normal">{p}</th>)}
              </tr>
            </thead>
            <tbody>
              {subjects.map((subject) => (
                <tr key={subject} className="border-t border-gray-200">
                  <td className="p-2 font-mono">{subject}</td>
                  {PERMISSIONS.map((permission) => {
                    const row = rowOf(subject, permission);
                    const effect = row?.effect ?? defaultEffect(subject, permission);
                    const locked = isLocked(subject, permission);
                    const effects: Effect[] = subject === 'org' ? ['allow', 'deny'] : ['allow', 'deny', 'inherit'];
                    return (
                      <td key={permission} className="p-2">
                        <select
                          aria-label={`${subject} ${permission}`}
                          value={effect}
                          disabled={locked}
                          title={locked ? 'Always allowed' : row ? `${row.changed_by}, ${new Date(row.changed_at).toLocaleString()}` : 'Default'}
                          onChange={(e) => void set(subject, permission, e.target.value as Effect)}
                          className={`rounded border px-1 py-0.5 ${effect === 'allow' ? 'bg-green-50' : effect === 'deny' ? 'bg-red-50' : 'bg-white'} ${row ? 'border-gray-500' : 'border-gray-200'}`}
                        >
                          {effects.map((e) => <option key={e} value={e}>{e}</option>)}
                        </select>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          <form className="mt-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); add(); }}>
            <input
              className="w-64 rounded border border-gray-300 px-2 py-1 font-mono"
              placeholder="team:pit-crew or user:octocat"
              aria-label="New subject"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
            <button className="rounded bg-gray-900 px-3 py-1 text-white" type="submit">Add row</button>
          </form>
          <p className="mt-2 text-gray-500">A dark border marks a cell with a row in the table. Point at it to see who changed it and when.</p>
        </div>
      )}
    </div>
  );
}
