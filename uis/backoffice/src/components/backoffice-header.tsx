import Link from "next/link";
import { AdminNavLink } from "./admin-nav-link";

type BackofficeHeaderProps = {
  activeView: "overview" | "incidents" | "inventory" | "suppliers" | "profile" | "knowledge" | "chat" | "rfp" | "rfp-approval" | "admin";
  badge: string;
};

export function BackofficeHeader({ activeView, badge }: BackofficeHeaderProps) {
  return (
    <header className="bo-header">
      <div className="container bo-header-inner">
        <div className="brand-block">
          <span className="brand-dot" />
          <div>
            <h1>Brasaland Backoffice</h1>
            <p>Operaciones, compras e incidencias · Consola interna</p>
          </div>
        </div>

        <nav className="bo-nav" aria-label="Secciones del backoffice">
          <Link className={activeView === "overview" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/overview">
            Resumen
          </Link>
          <Link className={activeView === "inventory" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/inventory/products">
            Inventario
          </Link>
          <Link className={activeView === "incidents" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/incidents">
            Incidencias
          </Link>
          <Link className={activeView === "suppliers" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/suppliers">
            Proveedores
          </Link>
          <Link className={activeView === "knowledge" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/knowledge">
            Conocimiento
          </Link>
          <Link className={activeView === "chat" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/chat">
            Chat
          </Link>
          <Link className={activeView === "rfp" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/rfp-intake">
            RFPs
          </Link>
          <Link className={activeView === "rfp-approval" ? "nav-link nav-link-active" : "nav-link"} href="/backoffice/rfp-approval">
            Aprobaciones RFP
          </Link>
          <AdminNavLink active={activeView === "admin"} />
          <Link className={activeView === "profile" ? "nav-link nav-link-active" : "nav-link"} href="/account/profile">
            Cuenta
          </Link>
        </nav>

        <span className="status-pill">{badge}</span>
      </div>
    </header>
  );
}
