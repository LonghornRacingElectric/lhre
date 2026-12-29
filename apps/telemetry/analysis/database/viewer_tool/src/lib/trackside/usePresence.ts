'use client';

// Client side of the trackside-live presence/leadership protocol (see
// app/api/motec/live/presence/route.ts). Heartbeats the server and reports this
// client's role. FAIL-OPEN: until the server explicitly says "mirror"/"full",
// the client is treated as full-control, so a presence glitch can never lock a
// solo strategist into read-only. After that, a failed heartbeat changes
// nothing: a mirror stays read-only, because its connection to the dash can
// still be open. A sign-in that ended is different: the page is read-only until
// the person signs in again. Also supports manual leadership transfer: a mirror can
// requestLeader(); the leader sees `requests` and grantLeader(id).

import { useCallback, useEffect, useRef, useState } from 'react';

export type PresenceRole = 'connecting' | 'leader' | 'mirror' | 'full';

export interface PresenceRequest { id: string; name: string }

export interface Presence {
  role: PresenceRole;
  /** Read-only iff the server demoted us (mirror or cap-full) or the sign-in ended. */
  isMirror: boolean;
  /** The sign-in ended. The server refuses everything until the person signs in again. */
  signedOut: boolean;
  clients: number;
  max: number;
  leader: string | null;
  clientId: string;
  /** This client's display name (editable). */
  name: string;
  setName: (n: string) => void;
  /** Pending control requests — for the leader's transfer popup. */
  requests: PresenceRequest[];
  /** Whether THIS client has an outstanding control request. */
  requested: boolean;
  requestLeader: () => void;
  grantLeader: (target: string) => void;
  denyLeader: (target: string) => void;
  /** Seize leadership at once. The server ignores it without trackside.lead. */
  forceLeader: () => void;
  /** Tell the server that this leader started a new session. */
  startSession: (session: string) => void;
  /** The id of the live session that this person started, on any of their computers. */
  startedSession: string | null;
  /** Session starter reclaim: instantly seize leadership on rejoin. The server
   *  ignores it from a person who did not start the session. */
  claimAsStarter: () => void;
  /** Leader locked to one client: no auto-hop while its phone sleeps. */
  locked: boolean;
  leaderName: string;
  /** Locked leader is silent — mirrors may takeLeader(). */
  leaderAway: boolean;
  lockLeader: () => void;
  unlockLeader: () => void;
  takeLeader: () => void;
}

export type PresenceState = Omit<Presence, 'requestLeader' | 'grantLeader' | 'denyLeader' | 'setName' | 'forceLeader' | 'startSession' | 'claimAsStarter' | 'lockLeader' | 'unlockLeader' | 'takeLeader'>;

export const FIRST_PRESENCE: PresenceState = {
  role: 'connecting', isMirror: false, signedOut: false, clients: 1, max: 3, leader: null, clientId: '', name: '', requests: [], requested: false,
  locked: false, leaderName: '', leaderAway: false, startedSession: null,
};

const CLIENT_ID_KEY = 'trackside-client-id';
const CLIENT_NAME_KEY = 'trackside-client-name';
const HEARTBEAT_MS = 4000;

function getClientId(): string {
  let id = localStorage.getItem(CLIENT_ID_KEY);
  if (!id) {
    id = `c-${Math.random().toString(36).slice(2, 10)}-${Date.now().toString(36)}`;
    localStorage.setItem(CLIENT_ID_KEY, id);
  }
  return id;
}

/** One heartbeat. Null means that the presence server gave no answer: a network
 *  error or a restart (502). A 401 means that the sign-in ended. */
export async function sendHeartbeat(body: Record<string, unknown>): Promise<Record<string, unknown> | null> {
  try {
    const res = await fetch('/api/motec/live/presence', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    });
    if (res.status === 401) return { signedOut: true };
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

/** The state after a heartbeat with the answer `j`. */
export function nextPresence(p: PresenceState, j: Record<string, unknown> | null, clientId: string, name: string): PresenceState {
  if (!j) return p.role === 'connecting' ? { ...p, role: 'leader' } : p;
  // The server gives the lead to another client, so this page must stop.
  if (j.signedOut) return { ...p, role: 'mirror', isMirror: true, signedOut: true, requests: [] };
  const role: PresenceRole = j.role === 'leader' || j.role === 'mirror' || j.role === 'full' ? j.role : 'leader';
  return {
    role,
    isMirror: role === 'mirror' || role === 'full',
    signedOut: false,
    clients: typeof j.clients === 'number' ? j.clients : 1,
    max: typeof j.max === 'number' ? j.max : 3,
    leader: (j.leader as string) ?? null,
    clientId,
    name,
    requests: Array.isArray(j.requests) ? (j.requests as PresenceRequest[]) : [],
    requested: !!j.requested,
    locked: !!j.locked,
    leaderName: typeof j.leaderName === 'string' ? j.leaderName : '',
    leaderAway: !!j.leaderAway,
    startedSession: typeof j.startedSession === 'string' ? j.startedSession : null,
  };
}

export function usePresence(enabled: boolean): Presence {
  const [s, setS] = useState<PresenceState>(FIRST_PRESENCE);
  const stopRef = useRef(false);
  const idRef = useRef('');
  const nameRef = useRef('');

  const post = useCallback(async (extra: Record<string, unknown>) => {
    const clientId = idRef.current; if (!clientId) return;
    const j = await sendHeartbeat({ clientId, name: nameRef.current, ...extra });
    if (!stopRef.current) setS((p) => nextPresence(p, j, clientId, nameRef.current));
  }, []);

  const setName = useCallback((n: string) => {
    nameRef.current = n;
    try { localStorage.setItem(CLIENT_NAME_KEY, n); } catch { /* quota */ }
    setS((p) => ({ ...p, name: n }));
    void post({});
  }, [post]);

  useEffect(() => {
    if (!enabled || typeof window === 'undefined') return;
    stopRef.current = false;
    idRef.current = getClientId();
    nameRef.current = localStorage.getItem(CLIENT_NAME_KEY) || '';
    setS((p) => ({ ...p, name: nameRef.current }));
    void post({});
    const iv = window.setInterval(() => post({}), HEARTBEAT_MS);
    const leave = () => {
      const payload = JSON.stringify({ clientId: idRef.current, leave: true });
      navigator.sendBeacon?.('/api/motec/live/presence', new Blob([payload], { type: 'application/json' }));
    };
    // A phone waking up re-announces at once instead of waiting for the next tick.
    const wake = () => { if (document.visibilityState === 'visible') void post({}); };
    window.addEventListener('beforeunload', leave);
    document.addEventListener('visibilitychange', wake);
    return () => { stopRef.current = true; window.clearInterval(iv); window.removeEventListener('beforeunload', leave); document.removeEventListener('visibilitychange', wake); leave(); };
  }, [enabled, post]);

  const requestLeader = useCallback(() => { void post({ action: 'request' }); }, [post]);
  const grantLeader = useCallback((target: string) => { void post({ action: 'grant', target }); }, [post]);
  const denyLeader = useCallback((target: string) => { void post({ action: 'deny', target }); }, [post]);
  const forceLeader = useCallback(() => { void post({ action: 'force' }); }, [post]);
  const startSession = useCallback((session: string) => { void post({ action: 'start', session }); }, [post]);
  const claimAsStarter = useCallback(() => { void post({ action: 'claim_starter' }); }, [post]);
  const lockLeader = useCallback(() => { void post({ action: 'lock' }); }, [post]);
  const unlockLeader = useCallback(() => { void post({ action: 'unlock' }); }, [post]);
  const takeLeader = useCallback(() => { void post({ action: 'take' }); }, [post]);

  return { ...s, setName, requestLeader, grantLeader, denyLeader, forceLeader, startSession, claimAsStarter, lockLeader, unlockLeader, takeLeader };
}
