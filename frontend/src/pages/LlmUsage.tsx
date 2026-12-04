import { useEffect, useState } from "react";
import { authHeaders } from "@/utils/api";
import { useAuthStore } from "@/stores/authStore";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/**
 * Admin LLM-usage billing view (round 13): month x tag x user aggregation
 * from GET /agent/llm-usage. Students never see this route -- the sidebar
 * entry is role-gated and the endpoint itself requires admin.
 */

interface TagAgg {
  calls: number;
  total_tokens: number;
}
interface MonthAgg {
  calls: number;
  total_tokens: number;
  prompt_tokens: number;
  completion_tokens: number;
  by_tag: Record<string, TagAgg>;
  by_user: Record<string, TagAgg>;
}
interface UsageResponse {
  months: Record<string, MonthAgg>;
  n_records: number;
  note?: string;
}

const fmt = (n: number) => n.toLocaleString("en-US");

export default function LlmUsage() {
  const user = useAuthStore((s) => s.user);
  const [months, setMonths] = useState(3);
  const [data, setData] = useState<UsageResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = async (n: number) => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(
        `/api/v1/agent/llm-usage?months=${n}`,
        { headers: authHeaders() },
      );
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Request failed (${res.status})`);
      }
      setData(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load usage");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (user?.role === "admin") load(months);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (user?.role !== "admin") {
    return (
      <div className="p-6">
        <Card>
          <CardHeader>
            <CardTitle>LLM Usage</CardTitle>
            <CardDescription>
              This billing view is restricted to administrators.
            </CardDescription>
          </CardHeader>
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-4 p-6">
      <div className="flex items-center gap-3">
        <h1 className="text-xl font-semibold">LLM Usage &amp; Billing</h1>
        <div className="ml-auto flex items-center gap-2">
          <Input
            type="number"
            min={1}
            max={24}
            value={months}
            onChange={(e) => setMonths(Number(e.target.value) || 1)}
            className="h-8 w-20"
            aria-label="Months"
          />
          <span className="text-sm text-muted-foreground">months</span>
          <Button
            size="sm"
            className="h-8"
            disabled={loading}
            onClick={() => load(months)}
          >
            {loading ? "Loading…" : "Refresh"}
          </Button>
        </div>
      </div>

      {error && (
        <Card className="border-destructive">
          <CardContent className="pt-4 text-sm text-destructive">
            {error}
          </CardContent>
        </Card>
      )}

      {data && (
        <>
          <p className="text-xs text-muted-foreground">
            {fmt(data.n_records)} metered calls in range. {data.note}
          </p>
          {Object.entries(data.months).map(([month, agg]) => (
            <Card key={month}>
              <CardHeader className="pb-2">
                <CardTitle className="text-base">{month}</CardTitle>
                <CardDescription>
                  {fmt(agg.calls)} calls · {fmt(agg.total_tokens)} tokens
                  ({fmt(agg.prompt_tokens)} prompt +{" "}
                  {fmt(agg.completion_tokens)} completion)
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <div>
                  <p className="mb-1 text-xs font-semibold text-muted-foreground">
                    By scenario
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(agg.by_tag)
                      .sort((a, b) => b[1].total_tokens - a[1].total_tokens)
                      .map(([tag, t]) => (
                        <Badge key={tag} variant="secondary">
                          {tag}: {fmt(t.calls)} calls /{" "}
                          {fmt(t.total_tokens)} tok
                        </Badge>
                      ))}
                  </div>
                </div>
                <div>
                  <p className="mb-1 text-xs font-semibold text-muted-foreground">
                    By user
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(agg.by_user)
                      .sort((a, b) => b[1].total_tokens - a[1].total_tokens)
                      .map(([u, t]) => (
                        <Badge key={u} variant="outline">
                          {u}: {fmt(t.calls)} calls /{" "}
                          {fmt(t.total_tokens)} tok
                        </Badge>
                      ))}
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </>
      )}
    </div>
  );
}
