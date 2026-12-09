/** The sections of the telemetry site, in navbar order. Every destination is an existing route. */
export interface NavItem {
  label: string;
  href: string;
  /** Whether this item is the current page. `focus` is the `?focus=` query value, if any. */
  active: (pathname: string, focus: string | null) => boolean;
}

export const NAV_ITEMS: NavItem[] = [
  { label: 'Trackside Live', href: '/trackside-live', active: (p, f) => p.startsWith('/trackside-live') && f !== 'car' },
  { label: 'Car Status', href: '/trackside-live?focus=car', active: (p, f) => p.startsWith('/trackside-live') && f === 'car' },
  { label: 'Log Sync', href: '/log-sync', active: (p) => p.startsWith('/log-sync') },
  { label: 'Grafana', href: '/dashboards', active: (p) => p.startsWith('/dashboards') },
  { label: 'LAPDOG', href: '/trackside-retro', active: (p) => p.startsWith('/trackside-retro') },
];
