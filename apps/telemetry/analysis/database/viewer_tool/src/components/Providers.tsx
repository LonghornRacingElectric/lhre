
'use client';

import { CarSelectionProvider } from '@/lib/carSelection';

export default function Providers({ children }: { children: React.ReactNode }) {
  return (
    <CarSelectionProvider>{children}</CarSelectionProvider>
  );
}
