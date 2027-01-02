'use client';

import { useEffect, useState } from 'react';
import type { Me } from './permissions';

export { can } from './permissions';

const RETRY_MS = 5000;

/**
 * The signed-in person and what they may do, or null until it loads. For display only: the server
 * checks every action. A failed request is sent again, because Trackside is read-only until this loads.
 */
export function useUser(): Me | null {
  const [user, setUser] = useState<Me | null>(null);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        const res = await fetch('/api/me');
        if (!res.ok) throw new Error(`/api/me: ${res.status}`);
        const me: Me | null = await res.json();
        if (!stopped) setUser(me);
      } catch {
        if (!stopped) timer = setTimeout(load, RETRY_MS);
      }
    };
    void load();
    return () => { stopped = true; clearTimeout(timer); };
  }, []);
  return user;
}

/** The sign-in proxy serves this path. `npm run dev` has no proxy, so there it is a 404. */
export const signOut = () => { window.location.href = '/oauth2/sign_out'; };
