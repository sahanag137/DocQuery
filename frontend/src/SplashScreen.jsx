import "./SplashScreen.css";

function SplashScreen({ onSelectUser, onSelectAdmin }) {
  return (
    <main className="splash-page">
      <div className="splash-container">
        <header className="splash-header">
          <div className="splash-brand-row">
            <div className="splash-logo" aria-hidden="true">D</div>
            <div className="splash-brand-text">
              <span className="splash-brand-name">DOCQUERY</span>
              <span className="splash-brand-tagline">AI DOCUMENT ASSISTANT</span>
            </div>
          </div>

          <h1 className="splash-title">Welcome to DocQuery</h1>
          <p className="splash-subtitle">
            Your intelligent workspace for document understanding and management.
          </p>
        </header>

        <section className="splash-options" aria-label="Role selection">
          <article className="splash-option-card splash-option-user">
            <div className="splash-option-top">
              <span className="splash-role-badge splash-role-badge-user">USER</span>
              <div className="splash-role-icon splash-role-icon-user" aria-hidden="true">
                <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
                  <circle cx="12" cy="7" r="4" />
                </svg>
              </div>
            </div>

            <div className="splash-option-body">
              <h2>User Workspace</h2>
              <p>
                Upload documents, ask questions, explore answers and manage your conversations.
              </p>
            </div>

            <button
              type="button"
              className="splash-btn splash-btn-user"
              onClick={onSelectUser}
            >
              Continue as User
              <span className="splash-btn-arrow" aria-hidden="true">-&gt;</span>
            </button>
          </article>

          <article className="splash-option-card splash-option-admin">
            <div className="splash-option-top">
              <span className="splash-role-badge splash-role-badge-admin">ADMIN</span>
              <div className="splash-role-icon splash-role-icon-admin" aria-hidden="true">
                <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
                  <path d="m9 12 2 2 4-4" />
                </svg>
              </div>
            </div>

            <div className="splash-option-body">
              <h2>Administration Panel</h2>
              <p>
                Manage users, monitor documents, review system activity and analyze platform performance.
              </p>
            </div>

            <button
              type="button"
              className="splash-btn splash-btn-admin"
              onClick={onSelectAdmin}
            >
              Continue as Admin
              <span className="splash-btn-arrow" aria-hidden="true">-&gt;</span>
            </button>
          </article>
        </section>
      </div>
    </main>
  );
}

export default SplashScreen;
