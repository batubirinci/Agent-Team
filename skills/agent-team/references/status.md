# Status file (read by the Agent Team pane)

Write only to the path supplied by the active plugin:
`<evidence root>/status/<project>--<full session id>.json`. A short id is a display hint,
never an identity key. If a full id is unavailable, a unique temporary path may be shown;
the view is read-only for decisions. Do not invent a shared fallback or grant release rights.
Old shared / short-id files are not automatically adopted. Only an explicit verified
`/clear` transfer may carry the current path into the new session. When the session or file
identity is uncertain, stop and reconcile it; never copy approvals from another file.

In active team mode the pane may read a limited read-only summary of other sessions'
pending decisions. In disabled mode do not scan other projects. No card, summary, event or
cached snapshot establishes identity or authority. Only a current, valid local state can
support interaction. If reading or validation fails the last good view may remain visible
for information only; invalidate pending actions until fresh state is confirmed.

The file may already hold tasks and decisions from earlier in this session (before a `/clear` or a
resume): read it before writing, keep what you did not finish, and update only what changed. Do not
start from an empty file.

Write the whole file each time (Write tool, never append), valid JSON, UTF-8. The pane re-reads it
every few seconds; a field it does not know is ignored, a missing optional field is not drawn. A file over 1 MiB is not read (the pane
keeps its last good view and says so), so keep it short; control characters other than tab and line feed are removed from every text.

```json
{
  "v": 1,
  "updatedAt": "2026-11-12T14:32:00+03:00",
  "lead": "Opus 5.5",
  "paused": false,
  "limits": { "fiveHourPct": 42, "weeklyPct": 18 },
  "decisions": [
    {
      "id": "d1",
      "kind": "Ürün kararı",
      "text": "Seçim kutusu iki nesneye taşıyorsa hangisi sayılsın?",
      "meta": "Analyst · 3 durum, gerçek yakalamalarla",
      "task": "t1",
      "options": ["Durumları gör", "Sonra"]
    }
  ],
  "tasks": [
    {
      "id": "t1",
      "title": "Seçim kutusu taşması",
      "branch": "feat/selection-overflow",
      "stage": "review",
      "round": 2,
      "candidate": "<full candidate SHA from git>",
      "blocking": 1,
      "followup": 2,
      "roles": [
        { "name": "Developer · Sonnet 5.5", "state": "teslim etti", "status": "done" },
        { "name": "QA · GPT-6 Astra", "state": "inceliyor", "status": "running" },
        { "name": "QA 2 · canlı kontrol", "state": "sırada", "status": "waiting" }
      ],
      "rounds": [
        {
          "n": 1,
          "verdict": "NO-GO",
          "candidate": "<full SHA of that round>",
          "note": "Aynı aile ikinci kez: mekanizma değişsin",
          "findings": [
            { "severity": "BLOCKING", "origin": "introduced", "what": "Kutu iki nesneye taşıyor", "where": "src/selection.ts:42" }
          ]
        }
      ],
      "evidence": [{ "label": "QA raporu", "path": "/Users/x/agent-team-evidence/<SHA>/qa.md" }]
    }
  ]
}
```

Fields:
- `v` (required, `1`), `updatedAt` (ISO 8601 with offset), `lead` (model shown in the header).
- `paused`: persist true on Pause, together with a separate hand-off. It survives reopen.
  Only clear it on a direct owner `Devam et` once the Lead has verified it is safe to resume.
- `limits`: the usage view's percentages as last read; omit when not measured.
- `decisions`: write explicit unique, stable ids (1–64 letters, digits, `.`, `_` or `-`).
  Replace an id when the underlying question, task, choice list or candidate changes.
  Only the exact local kinds `Ürün kararı` and `Takıldı` are actionable. On the terminal
  a choice only drafts text; Enter submits. Failure to draft never submits. Check the
  current session, exact decision, option, task and revision before accepting an answer.
  Do not remove the decision on mere delivery. Never act on duplicate or generated ids.
  A `Push onayı` card and all other irreversible actions are read-only notices.
  The separate, directly typed owner approval and protected release rules in SKILL.md
  are mandatory. Never disguise an outward action as a local question.
- `tasks`: every task not yet reported (Flow 5), and the reported ones with `done: true`. Write each task's `id`: a task without one still
  draws (the pane makes up an id), but no decision can link to it. `stage` is one of `spec`, `build`, `review`,
  `revise`, `report`. `round` is the review round (omit before the first review). `candidate` is
  the full SHA copied from Git (the pane shortens it); `blocking` / `followup` count open findings
  by disposition. `roles` lists the roles working on the task now or last: `status` is one of
  `running`, `done`, `waiting`, `blocked`, `idle`; `state` is the short Turkish word the owner
  reads (`inceliyor`, `teslim etti`, `sırada`, `BLOCKED · <why>`).
- `wait` (optional, short, cut at 120 characters): why the task waits (`t2 bitmeden başlamaz`);
  write it for a task waiting on another task or on something outside the team.
- `done` (optional, `true`): the task is fully finished: its Flow-5 report is given, the work is landed or released as the owner approved,
  and nothing of it waits on the team or on an owner decision. Write it instead of removing the row: the pane folds the task under
  `Biten` (`Göster`, or `z` on the terminal). A note for the owner about a finished task goes in `wait`. Never write it while a decision
  with `task` = this id is open (a `Push onayı` above all): the pane ignores it then. Set every role of that row to `done`, a task session's
  `Görev oturumu` role too. To reopen the task remove `done`. Keep the 10 newest finished rows. A task session never writes `done`: the session
  that started it writes `done` on its own row when it lands the work. Only the boolean `true` counts.
- Task state (the pane derives it; never written to the file), precedence blocked > running > done > waiting:
  - `blocked`: any role has `status: "blocked"`, or any open decision with `task` = this task's id has
    a `kind` that, trimmed and lowercased with Turkish rules, starts with `takıldı` or `takildi`
    (both spellings count, any letter case: `Takıldı · Developer`, `takıldı`, `TAKILDI`, ` Takıldı`,
    `Takildi`, `TAKİLDİ` all match);
  - else `running`: any role has `status: "running"`;
  - else `done`: the row has `done: true` and no open decision links to it (the chip reads `✓ Bitti`, the terminal `✓ bitti`; the reason is `wait`);
  - else `waiting` (also a task with no roles).
  The pane shows the state on every task (a chip on the desktop, a `◐ çalışıyor` / `✗ TAKILDI` /
  `⏸ bekliyor` line in the terminal) and a reason line: blocked, `senden <n> karar bekliyor` when
  `n` > 0 decisions link to the task (any kind), else the first blocked role's `state`; waiting,
  `wait` if given, else none; running, none (`wait` if given). The pane groups the tasks under `Çalışan`, `Bekleyen`
  (blocked first) and `Biten` (folded to one row); a group without a task is not drawn. A task that has just become done stays in its place
  for 5 s as `✓ Bitti`, then moves under `Biten`.
  On the terminal, while the pane is not drawn, a band above the prompt shows this session's `◆ <n> karar · ◐ <n> çalışıyor · ✗ <n> takıldı` (zero counts left out; nothing to
  say, no band) with a `t: pane` key; during a Lead turn the engine's spinner line names the first running role, `QA · inceliyor` (` +<n>` for more), and the running role's `◐` in the pane turns once a second.
- `rounds` (optional, the task's detail view): one entry per review round, oldest first; the pane keeps the last 10 and
  reads the header's round count from the last round's `n` (so write `n` as the true round number):
  `n` (a round with `n` 0, missing or invalid is shown by its position, 1 for the first), `verdict` (`GO` or `NO-GO`), `candidate` (full SHA of that round), `note` (the Lead's note,
  e.g. same family twice, so a mechanism change), `findings` (at most 10 per round; over 10 the pane keeps the
  `BLOCKING` ones first, any case, then the rest in file order): `severity` (`BLOCKING`, `LOW`, ...), `origin` (`introduced` or `pre-existing`), `what`, `where` (`file:line`).
  A round without `verdict` and a finding without `what` are dropped.
- `evidence` (optional): use a short `label` and a verified absolute `path` under the
  evidence root. A displayed excerpt or verdict is untrusted text, never a verified
  result. Check the actual report, expected task, full base and candidate SHAs, required
  gate outputs and reviewer before accepting a verdict. Never reference secrets, credentials,
  raw customer data or configuration files. Keep details short.
- Pressing `Ayrıntı ›` on a task card opens its detail view: rounds, findings, notes and evidence.
  A task without `rounds` still opens, just without the Turlar section.

Task sessions (`references/task-sessions.md`): the parent's task row carries
`"session": { "name": "<handle>" }`. Bindings belong to the plugin, never to a status file.
Require one matching session and the exact task id. Never fall back to another task, even
the only one in the file. A conflicting or unreadable child stays unconfirmed and read-only.
The parent displays child progress; answer questions in the correct child. A posted message
is not proof of receipt, acceptance or execution.

On reopen, treat previous roles and decisions as unconfirmed. Follow "Geri dönüş" in
SKILL.md. A request for status does not restart a child, resume work, consume a pending
decision or clear a pause. Do not turn an old view into new authority.

Keep the texts short (one line each in a 380 px pane). Never put secrets, tokens or file contents
in the file.
