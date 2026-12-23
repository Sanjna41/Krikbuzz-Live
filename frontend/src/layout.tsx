import { useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { ArrowUpRight, Menu, X } from "lucide-react";
import { useAuth } from "./AuthContext";
export function Brand({ compact = false }: { compact?: boolean }) {
  return <Link to="/" className="brand-lockup inline-flex items-center" aria-label="Krikbuzz Live home">
    <svg viewBox="0 0 44 44" className="brand-symbol" aria-hidden="true">
      <rect width="44" height="44" rx="12" fill="#b7f34a" />
      <circle cx="22" cy="22" r="13" fill="#101827" />
      <path d="M12 30c9-2 16-9 19-18M16 34c9-3 15-10 18-19" fill="none" stroke="#b7f34a" strokeWidth="2" strokeLinecap="round" />
      <path d="m12 18 4-2m-2 6 4-2" stroke="#b7f34a" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
    {!compact && <span className="brand-word">KRiKBUZZ <b>LIVE</b></span>}
  </Link>;
}

const navItems = [
  ["/", "Home"], ["/live", "Live Matches"],
  ["/predictions", "Predictions"], ["/leaderboard", "Leaderboard"],
] as const;

export function Navbar() {
  const [open, setOpen] = useState(false);
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const toggle = useRef<HTMLButtonElement>(null);
  const { pathname } = useLocation();
  useEffect(() => { setOpen(false); }, [pathname]);
  useEffect(() => {
    if (!open) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setOpen(false); toggle.current?.focus(); }
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [open]);
  const links = navItems.map(([path, label]) =>
    <NavLink key={path} to={path} end={path === "/"} onClick={() => setOpen(false)}>{label}
      {(path === "/predictions" || path === "/leaderboard") && <span className="nav-soon">Soon</span>}
    </NavLink>);
   const accounts = (
  <div className="account-actions">
    {user ? (
      <>
        <span className="account-note">Hi, {user.name}</span>
        <button
          type="button"
          onClick={() => {
            logout();
            navigate("/");
            setOpen(false);
          }}
        >
          Logout
        </button>
      </>
    ) : (
      <>
        <Link to="/login" onClick={() => setOpen(false)}>
          Sign In
        </Link>
        <Link to="/signup" onClick={() => setOpen(false)}>
          Sign Up
        </Link>
      </>
    )}
  </div>
);
  return <header className="site-header">
    <div className="shell header-inner">
      <Brand />
      <nav className="desktop-nav" aria-label="Main navigation">{links}</nav>
      <div className="desktop-accounts">{accounts}</div>
      <button ref={toggle} className="menu-toggle" aria-label={open ? "Close menu" : "Open menu"}
        aria-expanded={open} aria-controls="mobile-navigation" onClick={() => setOpen(!open)}>
        {open ? <X size={22} /> : <Menu size={22} />}
      </button>
    </div>
    {open && <div className="mobile-menu" id="mobile-navigation">
      <nav className="shell" aria-label="Mobile navigation">{links}{accounts}</nav>
    </div>}
  </header>;
}

export function StadiumArt() {
  return <svg className="stadium-art" viewBox="0 0 760 430" fill="none" aria-hidden="true" preserveAspectRatio="xMidYMid slice">
    <defs>
      <linearGradient id="sky" x2="0" y2="1">
        <stop stopColor="#101d35" /><stop offset=".62" stopColor="#253b4d" /><stop offset="1" stopColor="#142d32" />
      </linearGradient>
      <linearGradient id="field" x2=".2" y2="1">
        <stop stopColor="#426744" /><stop offset=".55" stopColor="#254e36" /><stop offset="1" stopColor="#102d27" />
      </linearGradient>
      <linearGradient id="stand" x2="0" y2="1">
        <stop stopColor="#314553" /><stop offset="1" stopColor="#111d28" />
      </linearGradient>
      <radialGradient id="glow">
        <stop stopColor="#e5ffbd" stopOpacity=".8" /><stop offset=".25" stopColor="#b7f34a" stopOpacity=".18" /><stop offset="1" stopColor="#b7f34a" stopOpacity="0" />
      </radialGradient>
      <pattern id="seats" width="6" height="5" patternUnits="userSpaceOnUse">
        <circle cx="2" cy="2" r=".85" fill="#9eafaa" opacity=".46" />
      </pattern>
      <clipPath id="stand-clip"><path d="M0 161Q372 237 760 143V252Q390 331 0 246Z" /></clipPath>
      <clipPath id="field-clip"><path d="M0 245Q390 324 760 245V430H0Z" /></clipPath>
    </defs>
    <path fill="url(#sky)" d="M0 0h760v430H0z" />
    <g opacity=".55" stroke="#658394" strokeWidth="1">
      <path d="M0 129Q365 204 760 104M0 144Q365 220 760 120" />
      <path d="M30 137v38m28-33v38m31-31v36m32-29v36m33-31v35m34-31v36m35-31v38m36-31v36m36-31v35m36-30v36m37-32v34m39-33v32m39-36v33m40-38v31m41-41v35m40-44v34m40-46v37m40-52v40" />
    </g>
    <path d="M0 161Q372 237 760 143V252Q390 331 0 246Z" fill="url(#stand)" />
    <path d="M0 161Q372 237 760 143V252Q390 331 0 246Z" fill="url(#seats)" />
    <g clipPath="url(#stand-clip)" stroke="#758b8d" strokeOpacity=".4" strokeWidth="2">
      <path d="M-20 181Q375 257 780 163M-20 195Q375 271 780 178M-20 210Q375 284 780 193M-20 225Q375 299 780 209M-20 239Q375 312 780 225" />
      <path d="M112 155 81 278m170-100-15 122m159-110 1 121m133-135 20 118m111-153 42 121" />
    </g>
    <path d="M0 161Q372 237 760 143" stroke="#758984" strokeWidth="4" />
    <path d="M0 245Q390 324 760 245V430H0Z" fill="url(#field)" />
    <g clipPath="url(#field-clip)" opacity=".3" fill="#79a25b">
      <path d="m350 260-94 170h-92l168-170zM385 260l-13 170h-88l84-170zM419 260l53 170h-86l16-170zM454 260l117 170h-83l-51-170zM486 260l207 170h-95l-126-170z" />
    </g>
    <path d="M-20 321Q375 400 782 316" stroke="#c7d5aa" strokeOpacity=".65" strokeWidth="2" />
    <path d="m320 430 51-146 42-2 89 148z" fill="#9b9060" opacity=".9" />
    <path d="m332 430 47-142m110 142-82-142m-72 108 151-4m-123-89 61-3" stroke="#dfd6a3" strokeOpacity=".75" strokeWidth="2" />
    <g stroke="#e7d8a2" strokeWidth="3" strokeLinecap="round">
      <path d="M379 300v-19m6 19v-19m6 19v-19m-13 0h14" />
      <path d="M384 395v-32m8 32v-32m8 32v-32m-17 0h18" />
    </g>
    <g className="stadium-lights">
      <ellipse cx="115" cy="81" rx="115" ry="98" fill="url(#glow)" />
      <ellipse cx="664" cy="61" rx="111" ry="94" fill="url(#glow)" />
      <g stroke="#819398" strokeWidth="3" opacity=".75">
        <path d="m102 178 9-91 9 91m-15-32h12m-10-27h9M652 151l8-83 10 81m-15-28h11m-9-24h8" />
      </g>
      <g fill="#efffcf">
        {[0, 1, 2, 3, 4, 5].map(n => <g key={n}>
          <rect x={87 + n * 9} y={72 - n * 1.1} width="6" height="5" rx="1" />
          <rect x={88 + n * 9} y={79 - n * 1.1} width="6" height="5" rx="1" />
          <rect x={637 + n * 9} y={54 + n * .8} width="6" height="5" rx="1" />
          <rect x={636 + n * 9} y={61 + n * .8} width="6" height="5" rx="1" />
        </g>)}
      </g>
    </g>
  </svg>;
}

const footerLinks = [["/about", "About"], ["/contact", "Contact"],
  ["/privacy", "Privacy Policy"], ["/terms", "Terms"]] as const;

export function Footer() {
  return <footer className="site-footer">
    <div className="shell footer-inner">
      <div><Brand /><p>Your cricket match centre for scores and every delivery.</p></div>
      <nav aria-label="Footer navigation">
        <Link to="/live">Live Matches</Link>
        {footerLinks.map(([path, name]) => <Link key={path} to={path}>{name}</Link>)}
      </nav>
    </div>
    <div className="shell footer-bottom">© {new Date().getFullYear()} Krikbuzz Live</div>
  </footer>;
}

const information: Record<string, { title: string; body: string }> = {
  predictions: { title: "Predictions", body: "Over predictions are coming soon." },
  leaderboard: { title: "Leaderboard", body: "The fan leaderboard is coming soon." },
  about: { title: "About Krikbuzz Live", body: "Krikbuzz Live brings cricket scores and ball-by-ball coverage into one match centre. Simulated matches are clearly labelled." },
  contact: { title: "Contact", body: "Contact details have not been published yet." },
  privacy: { title: "Privacy Policy", body: "A privacy policy has not been published yet." },
  terms: { title: "Terms", body: "Terms have not been published yet." },
};

export function InformationPage({ page }: { page: string }) {
  const info = information[page];
  return <section className="shell info-page">
    <span className="eyebrow">KRIKBUZZ LIVE</span>
    <h1>{info?.title ?? "Page not found"}</h1>
    <p>{info?.body ?? "This page is unavailable."}</p>
    <Link className="button button-secondary" to="/">Back to home <ArrowUpRight size={16} /></Link>
  </section>;
}
