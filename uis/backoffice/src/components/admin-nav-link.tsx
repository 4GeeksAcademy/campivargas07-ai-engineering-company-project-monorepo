'use client';

import Link from 'next/link';
import { useOptionalAuth } from '@/lib/auth/context';

export function AdminNavLink({ active }: { active: boolean }) {
  const auth = useOptionalAuth();
  if ((auth?.user?.user.role_rank ?? 0) < 3) return null;
  return (
    <Link className={active ? 'nav-link nav-link-active' : 'nav-link'} href="/backoffice/admin">
      Administración
    </Link>
  );
}
