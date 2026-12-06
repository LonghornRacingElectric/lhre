'use client';

import { Suspense, useState, useEffect } from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import Image from 'next/image';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Button } from '@/components/ui/button';
import { signOut, useSession } from 'next-auth/react';
import { NAV_ITEMS } from '@/components/navItems';

const linkClass = (active: boolean) =>
  `whitespace-nowrap rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${active ? 'bg-[#d97757] text-white' : 'text-gray-200 hover:bg-gray-700 hover:text-white'}`;

/** The section buttons. Split out so the query string (Car Status is `?focus=car`) can be read under a Suspense boundary. */
const NavButtons = ({ focus }: { focus: string | null }) => {
  const pathname = usePathname();
  return (
    <>
      {NAV_ITEMS.map((item) => {
        const active = item.active(pathname, focus);
        return (
          <Link key={item.label} href={item.href} className={linkClass(active)} aria-current={active ? 'page' : undefined}>
            {item.label}
          </Link>
        );
      })}
    </>
  );
};
const NavWithQuery = () => <NavButtons focus={useSearchParams().get('focus')} />;

const Banner = () => {
  const { data: session } = useSession();
  const [time, setTime] = useState("");
  const [date, setDate] = useState("");
  /* The LAPDOG viewer is short on vertical space, so on its pages this bar is a slim strip. */
  const pathname = usePathname();
  const small = pathname.startsWith('/trackside-retro');
  useEffect(() => {
    document.documentElement.style.setProperty('--nav-h', small ? '32px' : '56px');
    return () => { document.documentElement.style.removeProperty('--nav-h'); };
  }, [small]);

  useEffect(() => {
    const timer = setInterval(() => {
      const now = new Date();
      setTime(now.toLocaleTimeString());
      setDate(now.toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' }));
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  const handleSignOut = async () => {
    await signOut({ redirect: false, callbackUrl: '/login' });
    window.location.href = '/login'; // Force a hard reload to re-evaluate middleware
  };

  return (
<<<<<<< HEAD
    <div className="bg-gray-800 text-white w-full h-14 flex items-center justify-between px-4 fixed top-0 left-0 right-0 z-[1000]">
      <div className="flex items-center min-w-0">
        {/* On phones the sections sit in a menu; from md up they are buttons in the bar. */}
        <div className="md:hidden">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label="Open navigation">
                <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="3" y1="12" x2="21" y2="12"></line><line x1="3" y1="6" x2="21" y2="6"></line><line x1="3" y1="18" x2="21" y2="18"></line></svg>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              {NAV_ITEMS.map((item) => <DropdownMenuItem key={item.label} asChild><Link href={item.href}>{item.label}</Link></DropdownMenuItem>)}
              <DropdownMenuItem onClick={handleSignOut}>Logout</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <Link href="/trackside-live" className="flex items-center" aria-label="Trackside Live home">
          <Image src="/telem_logo.png" alt="Telemetry Logo" width={40} height={40} className="ml-2" />
        </Link>
        <nav className="ml-3 hidden md:flex items-center gap-1" aria-label="Sections">
          <Suspense fallback={<NavButtons focus={null} />}>
            <NavWithQuery />
          </Suspense>
        </nav>
        <span className="ml-4 hidden 2xl:inline truncate max-w-[20vw] text-sm text-gray-300">Welcome, {session?.user?.name || session?.user?.username || 'Guest'}</span>
=======
    <div className={`bg-gray-800 text-white w-full ${small ? 'h-8 text-xs' : 'h-14'} flex items-center justify-between px-4 fixed top-0 left-0 right-0 z-[1000]`}>
      <div className="flex items-center">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" className={small ? 'size-7' : undefined}>
              <svg xmlns="http://www.w3.org/2000/svg" width={small ? 18 : 24} height={small ? 18 : 24} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="3" y1="12" x2="21" y2="12"></line><line x1="3" y1="6" x2="21" y2="6"></line><line x1="3" y1="18" x2="21" y2="18"></line></svg>
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem asChild><Link href="/">Home</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/trackside-live">Trackside Live</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/trackside-live?focus=car">Car Status</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/log-sync">Log Sync</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/dashboards">Grafana</Link></DropdownMenuItem>
            <DropdownMenuItem onClick={handleSignOut}>Logout</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <Image src="/telem_logo.png" alt="Telemetry Logo" width={40} height={40} className={`ml-2 w-auto ${small ? 'h-5' : 'h-10'}`} />
        <span className="ml-2 hidden sm:inline truncate max-w-[40vw]">Welcome, {session?.user?.name || session?.user?.username || 'Guest'}</span>
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362
      </div>
      <div className="flex items-center">
        <span className="mr-4 hidden xl:inline">{date}</span>
        <span className="whitespace-nowrap">{time}</span>
        <button type="button" onClick={handleSignOut} className="ml-3 hidden md:inline rounded-md px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-700 hover:text-white">Logout</button>
      </div>
    </div>
  );
};

export default Banner;