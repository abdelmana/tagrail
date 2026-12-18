import { createContext, useContext } from "react";
import type { TokenResponse, User } from "./api";

export interface AuthValue {
  user: User | null;
  loading: boolean;
  can: (permission: string) => boolean;
  login: (username: string, password: string, ldap?: boolean) => Promise<void>;
  acceptTokens: (t: TokenResponse) => void;
  logout: () => Promise<void>;
}

export const AuthContext = createContext<AuthValue | null>(null);

export function useAuth(): AuthValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
