// Runs the whole dash in a test, with a stand-in for dashd's WebSocket.
import { readFileSync } from 'node:fs';
import { act, render, screen } from '@testing-library/react';
import App from './App';

const DASHD_URL = 'ws://localhost:8001/';

class FakeSocket {
  static open: FakeSocket[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  readyState = FakeSocket.CONNECTING;
  onopen: ((e: Event) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onclose: ((e: Event) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  constructor(readonly url: string) { FakeSocket.open.push(this); }
  send() {}
  close() { this.readyState = FakeSocket.CLOSED; }
}

/** The frame that dashd's own tests prove it sends for a car in Drive. */
export const DRIVING_FRAME = JSON.parse(readFileSync('../testdata/driving_frame.json', 'utf8'));

type Changes = { can?: object; mqtt?: object; pacing?: object; [key: string]: unknown };

/** Send one dashd frame: the driving frame with these values changed. */
export function send({ can, mqtt, pacing, ...rest }: Changes = {}) {
  const socket = FakeSocket.open[FakeSocket.open.length - 1];
  const data = JSON.stringify({
    ...DRIVING_FRAME,
    can: { ...DRIVING_FRAME.can, ...can },
    mqtt: { ...DRIVING_FRAME.mqtt, ...mqtt },
    pacing: { ...DRIVING_FRAME.pacing, ...pacing },
    ...rest,
  });
  act(() => socket.onmessage?.(new MessageEvent('message', { data })));
}

/** Start the dash as the kiosk browser does. Time moves only when a test moves it. */
export async function startDash({ now = '2026-06-21T12:00:00-05:00' } = {}) {
  vi.useFakeTimers({ now: new Date(now) });
  FakeSocket.open = [];
  vi.stubGlobal('WebSocket', FakeSocket);
  const page = render(<App />);
  await act(() => vi.advanceTimersByTimeAsync(0));
  const socket = FakeSocket.open[0];
  expect(socket.url).toBe(DASHD_URL);
  act(() => { socket.readyState = FakeSocket.OPEN; socket.onopen?.(new Event('open')); });
  return page;
}

/** Let time go by on the dash. */
export function wait(seconds: number) {
  act(() => { vi.advanceTimersByTime(seconds * 1000); });
}

afterEach(() => {
  vi.useRealTimers();
  localStorage.clear();
});

/** What the dash shows beside a label, such as `reading('SOC')` for "78%". */
export function reading(label: string): string {
  const el = screen.getByText(label, { exact: true });
  return (el.parentElement?.textContent ?? '').replace(label, '').trim();
}

/** The colored element that holds the reading beside a label. */
export function readingStyle(label: string): CSSStyleDeclaration {
  const value = screen.getByText(label, { exact: true }).parentElement?.querySelector<HTMLElement>('.value-display');
  if (!value) throw new Error(`no reading beside ${label}`);
  return value.style;
}
