export type AuthenticatedUser = {
  id: string;
  email: string;
  display_name: string;
};

export type AuthenticatedTenant = {
  id: string;
  name: string;
  slug: string;
};

export type AuthSession = {
  user: AuthenticatedUser;
  tenant: AuthenticatedTenant;
  roles: string[];
};

export type LoginRequest = {
  email: string;
  password: string;
};

export type AuthStatus = "checking" | "authenticated" | "unauthenticated" | "error";
