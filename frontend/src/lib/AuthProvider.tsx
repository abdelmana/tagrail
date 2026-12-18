import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { api, ApiError, tokens, type TokenResponse } from "./api";
import { AuthContext } from "./auth-context";

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const session = useSyncExternalStore(tokens.subscribe, tokens.get);
  const me = useQuery({
    queryKey: ["me"],
    queryFn: api.auth.me,
    enabled: !!session,
    staleTime: 5 * 60_000,
    retry: (n, e) => !(e instanceof ApiError && e.status === 401) && n < 6,
    retryDelay: (n) => Math.min(1000 * 2 ** n, 8000),
  });

  const user = session ? (me.data ?? null) : null;
  const unauthorized = me.error instanceof ApiError && me.error.status === 401;
  const perms = useMemo(() => new Set(user?.roles.flatMap((r) => r.permissions.map((p) => p.key)) ?? []), [user]);

  const acceptTokens = useCallback(
    (t: TokenResponse) => {
      tokens.set({ access: t.access_token, refresh: t.refresh_token });
      qc.setQueryData(["me"], t.user);
    },
    [qc],
  );

  const value = useMemo(
    () => ({
      user,
      loading: !!session && !me.data && !unauthorized,
      can: (p: string) => !!user && (user.is_superuser || perms.has(p)),
      acceptTokens,
      login: async (username: string, password: string, ldap = false) => {
        acceptTokens(await api.auth.login(username, password, ldap));
      },
      logout: async () => {
        await api.auth.logout().catch(() => undefined);
        tokens.set(null);
        qc.clear();
      },
    }),
    [user, session, me.data, unauthorized, perms, acceptTokens, qc],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
