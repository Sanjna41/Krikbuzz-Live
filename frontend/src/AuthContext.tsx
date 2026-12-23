import {
  createContext,
  useContext,
  useState,
  type ReactNode,
} from "react";

export type AuthUser = {
  id: number;
  name: string;
  email: string;
  role: string;
};

type AuthResponse = {
  token: string;
  user: AuthUser;
};

type AuthContextType = {
  user: AuthUser | null;
  token: string | null;
  signup: (name: string, email: string, password: string) => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
};

const AuthContext = createContext<AuthContextType | undefined>(undefined);

const apiBase = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

async function authenticate(
  endpoint: "signup" | "login",
  body: Record<string, string>
): Promise<AuthResponse> {
  let response: Response;

  try {
    response = await fetch(`${apiBase}/api/auth/${endpoint}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("Cannot connect to the cricket service. Please try again.");
  }

  const data = await response.json().catch(() => null);

  if (!response.ok) {
    const detail = data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((item: { msg?: string }) => item.msg || "Invalid input").join(", ")
          : "Authentication failed. Please try again.";

    throw new Error(message);
  }

  if (!data?.token || !data?.user) {
    throw new Error("The server returned an invalid authentication response.");
  }

  return data as AuthResponse;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [token, setToken] = useState<string | null>(null);

  async function signup(name: string, email: string, password: string) {
    const result = await authenticate("signup", { name, email, password });
    setUser(result.user);
    setToken(result.token);
  }

  async function login(email: string, password: string) {
    const result = await authenticate("login", { email, password });
    setUser(result.user);
    setToken(result.token);
  }

  function logout() {
    setUser(null);
    setToken(null);
  }

  return (
    <AuthContext.Provider value={{ user, token, signup, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);

  if (!context) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }

  return context;
}
