'use client';

import { useEffect, useState } from 'react';
import type { AccessUser } from './access';

/** The signed-in person, or null until it loads. For display only: the server checks every action. */
export function useUser(): AccessUser | null {
  const [user, setUser] = useState<AccessUser | null>(null);
  useEffect(() => {
    fetch('/api/me').then((r) => (r.ok ? r.json() : null)).then(setUser).catch(() => {});
  }, []);
  return user;
}

/** The sign-in proxy serves this path. `npm run dev` has no proxy, so there it is a 404. */
export const signOut = () => { window.location.href = '/oauth2/sign_out'; };
