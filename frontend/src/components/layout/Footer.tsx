import { useEffect, useState } from "react";

interface HealthInfo {
  status?: string;
  version?: string;
}

/**
 * Footer showing the running backend release (from /api/v1/health) so users
 * can quote the exact version when reporting issues (delivery-design §3).
 * Renders nothing version-wise until the health check answers; failures are
 * silent — the footer is informational, never blocking.
 */
export function Footer() {
  const [version, setVersion] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    // /health (not /api/v1/health): nginx proxies this backend endpoint at
    // root level, and it is on the backend's public-path list.
    fetch("/health")
      .then((r) => (r.ok ? r.json() : null))
      .then((data: HealthInfo | null) => {
        if (!cancelled && data?.version) setVersion(data.version);
      })
      .catch(() => {
        /* backend unreachable — footer just omits the version */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <footer data-testid="app-footer" className="border-t py-3 text-center text-xs text-muted-foreground">
      <span>Meta2bAnalyst{version ? ` v${version}` : ""}</span>
      <span className="mx-2">·</span>
      <a
        href="https://github.com/HuangShiLab/Meta2bAnalyst"
        target="_blank"
        rel="noreferrer"
        className="hover:underline"
      >
        HuangShiLab/Meta2bAnalyst
      </a>
    </footer>
  );
}
