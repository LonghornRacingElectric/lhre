import type { Metadata } from 'next';
import './globals.css';
export const metadata:Metadata={title:'Track Maker — Track Library',description:'Draw, save, and share drive day tracks at Pickle.'};
export default function Layout({children}:{children:React.ReactNode}){return <html lang="en"><body>{children}</body></html>}
