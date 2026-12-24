import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import { ISSUE } from "../format";
import { Notice, Pager, RecordTable } from "../ui";

const LIMIT = 50;
export function Review() {
  const [issue, setIssue] = useState("");
  const [offset, setOffset] = useState(0);
  const stats = useQuery({ queryKey: ["stats"], queryFn: api.stats });
  const list = useQuery({
    queryKey: ["review", issue, offset], queryFn: () => api.records({ status: "needs_review", issue, offset, limit: LIMIT }), placeholderData: keepPreviousData, refetchInterval: 5000,
  });
  const pick = (code: string) => { setIssue(code); setOffset(0); };
  return (
    <main>
      <div className="bar"><h1>Needs review</h1></div>
      <div className="filters" role="group" aria-label="Filter by problem">
        <button aria-pressed={!issue} onClick={() => pick("")}>All</button>
        {stats.data?.issues.map((i) => <button key={i.code} aria-pressed={issue === i.code} onClick={() => pick(i.code)}>{ISSUE[i.code] ?? i.code} <span>{i.records}</span></button>)}
      </div>
      {list.error && <Notice tone="error">{list.error.message}</Notice>}
      {list.data && <RecordTable rows={list.data.records} empty="Nothing is waiting for review." />}
      <Pager offset={offset} limit={LIMIT} total={list.data?.total ?? 0} go={setOffset} />
    </main>
  );
}
