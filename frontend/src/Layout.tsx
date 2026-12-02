import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useBootstrap, useTransferStatus } from "./api/hooks";
import AssistanceIndicator from "./components/AssistanceIndicator";
import { STAGES, isStageAvailable } from "./stages";

export default function Layout() {
  const bootstrap = useBootstrap();
  const transfer = useTransferStatus(bootstrap.isSuccess);
  const transferUnlocked = transfer.data?.unlocked ?? false;
  const { pathname } = useLocation();
  const mainRef = useRef<HTMLElement>(null);
  const firstRender = useRef(true);
  const [announcement, setAnnouncement] = useState("");

  // On route change: move focus to the page heading (or main) and announce the page.
  useEffect(() => {
    const stage = STAGES.find((s) => s.path === pathname);
    const name = stage ? stage.label : "Page";
    document.title = `${name} - SQL Investigation Lab`;
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    const main = mainRef.current;
    const target = (main?.querySelector("h2") as HTMLElement | null) ?? main;
    if (target) {
      target.setAttribute("tabindex", "-1");
      target.focus({ preventScroll: false });
    }
    setAnnouncement(`${name} page`);
  }, [pathname]);

  const notice = bootstrap.data?.new_session ? bootstrap.data.notice : null;

  return (
    <>
      <a className="skip-link" href="#main">Skip to main content</a>
      <header className="site-header">
        <h1>SQL Investigation Lab</h1>
        <nav aria-label="Stages">
          <ul className="stage-nav">
            {STAGES.map((s) => (
              <li key={s.path}>
                {isStageAvailable(s, transferUnlocked) ? (
                  <NavLink to={s.path}>{s.label}</NavLink>
                ) : (
                  <span className="stage-locked">
                    {s.label} <span className="muted">(locked until your report matches)</span>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </nav>
        <AssistanceIndicator ready={bootstrap.isSuccess} />
      </header>
      <div aria-live="polite" className="sr-only">{announcement}</div>
      <main id="main" ref={mainRef} tabIndex={-1}>
        {notice && (
          <div role="status" className="notice">
            <p>{notice}</p>
          </div>
        )}
        {bootstrap.isError && (
          <div role="alert" className="notice error">
            <p>
              We could not start your session. Check your connection and reload the page to try
              again.
            </p>
          </div>
        )}
        <Outlet context={{ ready: bootstrap.isSuccess }} />
      </main>
      <footer className="site-footer">
        <h2>Privacy notice</h2>
        <p>
          This lab stores your queries, results, hypotheses, notes and hints against an anonymous
          session identified by a cookie. There are no accounts and no personal details are
          requested. Session data is deleted after 30 days of inactivity.
        </p>
      </footer>
    </>
  );
}
