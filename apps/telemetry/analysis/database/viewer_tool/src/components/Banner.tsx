'use client';

import { Suspense, useState, useEffect } from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import Image from 'next/image';
import Link from 'next/link';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Button } from '@/components/ui/button';
import { signOut, useSession } from 'next-auth/react';
import { NAV_ITEMS } from '@/components/navItems';
import ThemeToggle from '@/components/ThemeToggle';

const linkClass = (active: boolean, small: boolean) =>
  `whitespace-nowrap rounded-full ${small ? 'px-3 py-0.5 text-xs' : 'px-4 py-1.5 text-sm'} font-medium transition-colors ${active ? 'bg-[#b9532f] text-white shadow-sm' : 'text-gray-300 hover:bg-white/10 hover:text-white'}`;

/** The section buttons. Split out so the query string (Car Status is `?focus=car`) can be read under a Suspense boundary. */
const NavButtons = ({ focus, small = false }: { focus: string | null; small?: boolean }) => {
  const pathname = usePathname();
  return (
    <>
      {NAV_ITEMS.map((item) => {
        const active = item.active(pathname, focus);
        return (
          <Link key={item.label} href={item.href} className={linkClass(active, small)} aria-current={active ? 'page' : undefined}>
            {item.label}
          </Link>
        );
      })}
    </>
  );
};
const NavWithQuery = ({ small }: { small: boolean }) => <NavButtons focus={useSearchParams().get('focus')} small={small} />;

const Banner = () => {
  const { data: session } = useSession();
  const [time, setTime] = useState("");
  const [date, setDate] = useState("");
  /* One slim bar on every page; pages read its height from --nav-h. */
  const pathname = usePathname();
  const small = true; // the same slim bar on every page
  useEffect(() => {
    document.documentElement.style.setProperty('--nav-h', small ? '36px' : '56px');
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
    <div className={`bg-gray-900/95 backdrop-blur text-white w-full ${small ? 'h-9 text-xs' : 'h-14'} flex items-center justify-between px-4 fixed top-0 left-0 right-0 z-[1000] border-b border-white/10 shadow-md`}>
      <div className="flex items-center min-w-0">
        {/* On phones the sections sit in a menu; from md up they are buttons in the bar. */}
        <div className="md:hidden">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label="Open navigation" className={small ? 'size-7' : undefined}>
                <svg xmlns="http://www.w3.org/2000/svg" width={small ? 18 : 24} height={small ? 18 : 24} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="3" y1="12" x2="21" y2="12"></line><line x1="3" y1="6" x2="21" y2="6"></line><line x1="3" y1="18" x2="21" y2="18"></line></svg>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              {NAV_ITEMS.map((item) => <DropdownMenuItem key={item.label} asChild><Link href={item.href}>{item.label}</Link></DropdownMenuItem>)}
              <DropdownMenuItem onClick={handleSignOut}>Logout</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <Link href="/trackside-live" className="flex items-center" aria-label="Trackside Live home">
          <Image src="/telem_logo.png" alt="Telemetry Logo" width={40} height={40} className={`ml-2 w-auto ${small ? 'h-5' : 'h-10'}`} />
        </Link>
        <span className="ml-3 hidden md:block h-5 w-px bg-white/15" aria-hidden="true" />
        <nav className="ml-3 hidden md:flex items-center gap-0.5 rounded-full bg-white/5 p-0.5" aria-label="Sections">
          <Suspense fallback={<NavButtons focus={null} small={small} />}>
            <NavWithQuery small={small} />
          </Suspense>
        </nav>
        <span className="ml-4 hidden 2xl:inline truncate max-w-[20vw] text-gray-300">Welcome, {session?.user?.name || session?.user?.username || 'Guest'}</span>
      </div>
      <div className="flex items-center">
        <span className="mr-3 hidden xl:inline text-gray-400">{date}</span>
        <span className="whitespace-nowrap font-mono tabular-nums text-gray-300">{time}</span>
        <ThemeToggle className="ml-3" />
        <button type="button" onClick={handleSignOut} className={`ml-3 hidden md:inline rounded-full border border-white/15 ${small ? 'px-3 py-0.5 text-xs' : 'px-4 py-1 text-sm'} text-gray-300 transition-colors hover:border-white/30 hover:bg-white/10 hover:text-white`}>Logout</button>
      </div>
    </div>
  );
};

export default Banner;