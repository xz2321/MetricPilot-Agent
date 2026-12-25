import { useEffect, useState } from "react";
import { CheckCircle2, Database, Loader2, Plus, Trash2 } from "lucide-react";
import {
  createDatasource,
  createExternalDraft,
  deleteDatasource,
  fetchDatasources,
  fetchDatasourceTables,
  testDatasource,
} from "../../lib/api";
import type {
  DataSourceSummary,
  ExternalDbForm,
  KnowledgeBaseSummary,
} from "../../types/api";

interface ExternalDbTabProps {
  knowledgeBases: KnowledgeBaseSummary[];
  onOpenDraft: (draftId: string) => void;
}

const INITIAL_FORM: ExternalDbForm = {
  name: "",
  dialect: "postgres",
  host: "localhost",
  port: 5432,
  database: "",
  username: "",
  password: "",
  schema_name: "public",
};

export function ExternalDbTab({ knowledgeBases, onOpenDraft }: ExternalDbTabProps) {
  const [datasources, setDatasources] = useState<DataSourceSummary[]>([]);
  const [form, setForm] = useState<ExternalDbForm>(INITIAL_FORM);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testMsg, setTestMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [selectedDsId, setSelectedDsId] = useState<string | null>(null);
  const [targetKbId, setTargetKbId] = useState("");
  const [tables, setTables] = useState<Array<{ name: string; table_type: string }>>([]);
  const [selectedTables, setSelectedTables] = useState<string[]>([]);
  const [kbName, setKbName] = useState("");
  const [loadingTables, setLoadingTables] = useState(false);
  const [introspecting, setIntrospecting] = useState(false);

  const loadDatasources = async () => {
    try {
      setDatasources(await fetchDatasources());
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载数据源失败");
    }
  };

  useEffect(() => {
    void loadDatasources();
  }, []);

  const handleTest = async () => {
    setTesting(true);
    setTestMsg(null);
    setError(null);
    try {
      const res = await testDatasource(form);
      setTestMsg(`连接成功：${res.version}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "连接失败");
    } finally {
      setTesting(false);
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await createDatasource(form);
      setForm(INITIAL_FORM);
      setTestMsg(null);
      await loadDatasources();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存数据源失败");
    } finally {
      setSaving(false);
    }
  };

  const handleInspectTables = async (dsId: string) => {
    setSelectedDsId(dsId);
    setTargetKbId("");
    setSelectedTables([]);
    setLoadingTables(true);
    setError(null);
    try {
      setTables(await fetchDatasourceTables(dsId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "读取数据表失败");
    } finally {
      setLoadingTables(false);
    }
  };

  const sameDsKbs = selectedDsId
    ? knowledgeBases.filter((kb) => kb.datasource_id === selectedDsId)
    : [];
  const appendTargetKb = sameDsKbs.find((kb) => kb.id === targetKbId);
  const existingTableSet = new Set(appendTargetKb?.tables || []);

  const handleGenerateDraft = async () => {
    if (!selectedDsId || selectedTables.length === 0) return;
    setIntrospecting(true);
    setError(null);
    try {
      const draft = await createExternalDraft(
        selectedDsId,
        selectedTables,
        targetKbId ? undefined : kbName,
        targetKbId || undefined
      );
      onOpenDraft(draft.draft_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "抓取结构生成草稿失败");
    } finally {
      setIntrospecting(false);
    }
  };

  const toggleTable = (name: string) => {
    setSelectedTables((prev) =>
      prev.includes(name) ? prev.filter((t) => t !== name) : [...prev, name]
    );
  };

  return (
    <div className="space-y-4">
      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}
      {testMsg && (
        <div className="flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          {testMsg}
        </div>
      )}

      <form
        onSubmit={handleCreate}
        className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3"
      >
        <div className="text-xs font-semibold text-slate-800">
          新增外部只读数据源（凭证经 Fernet 加密存储）
        </div>
        <div className="grid gap-2.5 sm:grid-cols-4">
          <input
            required
            placeholder="数据源名称"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <select
            value={form.dialect}
            onChange={(e) => {
              const dialect = e.target.value as
                | "postgres"
                | "mysql"
                | "starrocks"
                | "doris"
                | "clickhouse"
                | "mssql";
              const defaultPort =
                dialect === "mysql"
                  ? 3306
                  : dialect === "postgres"
                    ? 5432
                    : dialect === "clickhouse"
                      ? 8123
                      : dialect === "mssql"
                        ? 1433
                        : 9030;
              const defaultSchema =
                dialect === "postgres"
                  ? "public"
                  : dialect === "clickhouse"
                    ? "default"
                    : dialect === "mssql"
                      ? "dbo"
                      : form.database;
              setForm({
                ...form,
                dialect,
                port: defaultPort,
                schema_name: defaultSchema,
              });
            }}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          >
            <option value="postgres">PostgreSQL</option>
            <option value="mysql">MySQL</option>
            <option value="starrocks">StarRocks (MySQL 协议)</option>
            <option value="doris">Apache Doris (MySQL 协议)</option>
            <option value="clickhouse">ClickHouse (HTTP 8123)</option>
            <option value="mssql">SQL Server / MSSQL (1433)</option>
          </select>
          <input
            required
            placeholder="主机地址"
            value={form.host}
            onChange={(e) => setForm({ ...form, host: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <input
            required
            type="number"
            placeholder="端口"
            value={form.port}
            onChange={(e) => setForm({ ...form, port: Number(e.target.value) })}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <input
            required
            placeholder="数据库名"
            value={form.database}
            onChange={(e) => setForm({ ...form, database: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <input
            placeholder="Schema (PG 默认 public)"
            value={form.schema_name || ""}
            onChange={(e) => setForm({ ...form, schema_name: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <input
            required
            placeholder="只读账号"
            value={form.username}
            onChange={(e) => setForm({ ...form, username: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <input
            required
            type="password"
            placeholder="密码"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
        </div>
        <div className="flex justify-end gap-2">
          <button
            type="button"
            disabled={testing}
            onClick={() => void handleTest()}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            {testing ? "测试中..." : "测试连接"}
          </button>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
          >
            <Plus className="h-3.5 w-3.5" />
            {saving ? "保存中..." : "保存数据源"}
          </button>
        </div>
      </form>

      <div className="space-y-2">
        <div className="text-xs font-semibold text-slate-700">已连接外部数据源</div>
        {datasources
          .filter((d) => d.kind !== "local_dw")
          .map((ds) => (
            <div
              key={ds.id}
              className="flex items-center justify-between rounded-xl border border-slate-200 bg-white p-3"
            >
              <div className="flex items-center gap-2">
                <Database className="h-4 w-4 text-indigo-600" />
                <div>
                  <div className="text-xs font-semibold text-slate-900">
                    {ds.name}{" "}
                    <span className="ml-1 rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                      {ds.dialect} · {ds.schema_name}
                    </span>
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handleInspectTables(ds.id)}
                  className="rounded-lg bg-indigo-50 px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                >
                  选择数据表建库
                </button>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      await deleteDatasource(ds.id);
                      await loadDatasources();
                    } catch (err) {
                      setError(err instanceof Error ? err.message : "删除失败");
                    }
                  }}
                  className="rounded-lg border border-slate-200 p-1.5 text-slate-400 hover:text-rose-600"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}
      </div>

      {selectedDsId && (
        <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-800">
              勾选需要纳入知识库的表（直连查询，不搬运原始数据）
            </span>
            {loadingTables && <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />}
          </div>

          <div className="grid max-h-40 grid-cols-2 gap-1.5 overflow-y-auto sm:grid-cols-3">
            {tables.map((t) => {
              const alreadyInKb = existingTableSet.has(t.name);
              return (
                <label
                  key={t.name}
                  className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs ${
                    alreadyInKb
                      ? "cursor-not-allowed border-slate-200 bg-slate-100 text-slate-400"
                      : "cursor-pointer border-slate-200 bg-white"
                  }`}
                >
                  <input
                    type="checkbox"
                    disabled={alreadyInKb}
                    checked={!alreadyInKb && selectedTables.includes(t.name)}
                    onChange={() => toggleTable(t.name)}
                  />
                  <span className="truncate font-mono">{t.name}</span>
                  {alreadyInKb && (
                    <span className="ml-auto shrink-0 text-[10px]">已在库中</span>
                  )}
                </label>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={targetKbId}
              onChange={(e) => {
                const nextId = e.target.value;
                setTargetKbId(nextId);
                const nextKb = sameDsKbs.find((k) => k.id === nextId);
                if (nextKb) {
                  const existing = new Set(nextKb.tables);
                  setSelectedTables((prev) => prev.filter((t) => !existing.has(t)));
                }
              }}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-indigo-500"
            >
              <option value="">新建知识库</option>
              {sameDsKbs.map((kb) => (
                <option key={kb.id} value={kb.id}>
                  追加到：{kb.name} ({kb.table_count}表)
                </option>
              ))}
            </select>
            <input
              type="text"
              disabled={Boolean(targetKbId)}
              value={appendTargetKb ? appendTargetKb.name : kbName}
              onChange={(e) => setKbName(e.target.value)}
              placeholder="知识库名称（可选）"
              className="flex-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500 disabled:bg-slate-100 disabled:text-slate-500"
            />
            <button
              type="button"
              disabled={introspecting || selectedTables.length === 0}
              onClick={() => void handleGenerateDraft()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
            >
              {introspecting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {targetKbId ? "生成追加草稿" : "抓取画像并生成草稿"} ({selectedTables.length})
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
