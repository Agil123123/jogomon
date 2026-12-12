// ============================================================
// JOGO-MON — Zustand Auth Store
// JM-06/07: token TIDAK lagi disimpan di localStorage. JWT ada di
// httpOnly cookie (backend yang set/hapus). Store ini hanya menyimpan
// identitas user (bukan rahasia) untuk tampilan + guard halaman.
// ============================================================
import { create } from 'zustand';

interface User {
  id: string;
  username: string;
  role: 'admin' | 'viewer' | 'super_admin';
  email?: string | null;
  impersonated_by?: string | null;
}

interface AuthState {
  user: User | null;
  isAuthenticated: boolean;
  hasHydrated: boolean;
  login: (user: User) => void;
  logout: () => void;
  hydrate: () => void;
}

function readInitialAuth(): Pick<AuthState, 'user' | 'isAuthenticated'> {
  if (typeof window === 'undefined') return { user: null, isAuthenticated: false };
  try {
    // Bersihkan sisa token lama (pra-cookie) supaya tidak ada token di storage.
    localStorage.removeItem('jm_token');
    const userStr = localStorage.getItem('jm_user');
    if (userStr && userStr !== 'null' && userStr !== 'undefined') {
      const user = JSON.parse(userStr) as User;
      if (user?.id && user?.username) return { user, isAuthenticated: true };
    }
  } catch {}
  return { user: null, isAuthenticated: false };
}

export const useAuthStore = create<AuthState>((set) => ({
  ...readInitialAuth(),
  hasHydrated: typeof window === 'undefined' ? false : true,

  login: (user: User) => {
    if (typeof window !== 'undefined') {
      localStorage.setItem('jm_user', JSON.stringify(user));
    }
    set({ user, isAuthenticated: true, hasHydrated: true });
  },

  logout: () => {
    if (typeof window !== 'undefined') {
      localStorage.removeItem('jm_user');
    }
    set({ user: null, isAuthenticated: false, hasHydrated: true });
  },

  hydrate: () => {
    if (typeof window === 'undefined') return;
    const cur = readInitialAuth();
    if (cur.user) {
      set({ user: cur.user, isAuthenticated: true, hasHydrated: true });
    } else {
      set({ user: null, isAuthenticated: false, hasHydrated: true });
    }
  },
}));
