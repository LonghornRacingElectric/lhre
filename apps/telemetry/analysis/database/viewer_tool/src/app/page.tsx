import { redirect } from 'next/navigation';

// There is no separate landing page: Trackside Live is the home page, and every section is reached from the top navbar.
export default function HomePage() {
  redirect('/trackside-live');
}
