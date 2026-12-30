export class ApiException extends Error {
  statusCode: number;

  constructor(statusCode: number, message: string) {
    super(message);
    this.name = "ApiException";
    this.statusCode = statusCode;
  }
}

export type SearchImage = {
  index: number;
  name: string;
  width: number | null;
  height: number | null;
  bytes: number;
  saved: boolean;
};

export type SearchJob = {
  id: string;
  query: string;
  engine: string;
  limit: number;
  state: string;
  found: number;
  images: SearchImage[];
  error: string | null;
  createdAt: number;
  updatedAt: number;
  finishedAt: number | null;
};

export type LibraryItem = {
  id: string;
  name: string;
  title: string;
  query: string;
  engine: string;
  width: number | null;
  height: number | null;
  bytes: number;
  ext: string;
  mime: string;
  createdAt: number;
};

export type CoreHealth = {
  status: string;
  version: string;
  python: string;
  icrawler: string;
  engines: string[];
  maxLimit: number;
  libraryCount: number;
};

function str(value: unknown, fallback = ""): string {
  if (value === null || value === undefined) return fallback;
  return String(value);
}

function num(value: unknown, fallback = 0): number {
  if (typeof value === "number") return value;
  if (typeof value === "string") {
    const parsed = Number.parseInt(value, 10);
    return Number.isNaN(parsed) ? fallback : parsed;
  }
  return fallback;
}

function optionalNum(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  return null;
}

function parseSearchImage(raw: Record<string, unknown>): SearchImage {
  return {
    index: num(raw.index),
    name: str(raw.name),
    width: optionalNum(raw.width),
    height: optionalNum(raw.height),
    bytes: num(raw.bytes),
    saved: raw.saved === true,
  };
}

function parseSearchJob(raw: Record<string, unknown>): SearchJob {
  const images = Array.isArray(raw.images)
    ? raw.images
        .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
        .map(parseSearchImage)
    : [];
  return {
    id: str(raw.id),
    query: str(raw.query),
    engine: str(raw.engine, "bing"),
    limit: num(raw.limit),
    state: str(raw.state, "queued"),
    found: num(raw.found),
    images,
    error: raw.error === null || raw.error === undefined ? null : str(raw.error),
    createdAt: num(raw.created_at),
    updatedAt: num(raw.updated_at),
    finishedAt: raw.finished_at === null || raw.finished_at === undefined ? null : num(raw.finished_at),
  };
}

function parseLibraryItem(raw: Record<string, unknown>): LibraryItem {
  return {
    id: str(raw.id),
    name: str(raw.name),
    title: str(raw.title),
    query: str(raw.query),
    engine: str(raw.engine),
    width: optionalNum(raw.width),
    height: optionalNum(raw.height),
    bytes: num(raw.bytes),
    ext: str(raw.ext),
    mime: str(raw.mime, "application/octet-stream"),
    createdAt: num(raw.created_at),
  };
}

export function isActive(job: SearchJob | null): boolean {
  return job !== null && (job.state === "queued" || job.state === "searching");
}

export class PicPocketApi {
  port: number;
  token: string;

  constructor(port: number, token: string) {
    this.port = port;
    this.token = token;
  }

  origin(): string {
    return `http://127.0.0.1:${this.port}`;
  }

  headers(): Record<string, string> {
    return { Authorization: `Bearer ${this.token}` };
  }

  searchImageUrl(jobId: string, index: number): string {
    return `${this.origin()}/api/v1/search/${jobId}/images/${index}`;
  }

  libraryImageUrl(id: string): string {
    return `${this.origin()}/api/v1/library/${id}/content`;
  }

  async request(
    method: string,
    path: string,
    body?: Record<string, unknown>,
    authenticated = true,
  ): Promise<Record<string, unknown>> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (authenticated) headers.Authorization = `Bearer ${this.token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let response: Response;
    try {
      response = await fetch(`${this.origin()}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (error) {
      throw new ApiException(0, error instanceof Error ? error.message : "Network error");
    }
    const text = await response.text();
    let data: Record<string, unknown> = {};
    if (text.length > 0) {
      try {
        const parsed: unknown = JSON.parse(text);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          data = parsed as Record<string, unknown>;
        }
      } catch {
        throw new ApiException(response.status, "The local service returned an unexpected response.");
      }
    }
    if (response.status >= 400) {
      throw new ApiException(response.status, str(data.error, `Request failed (${response.status})`));
    }
    return data;
  }

  async health(): Promise<CoreHealth> {
    const data = await this.request("GET", "/health", undefined, false);
    return {
      status: str(data.status),
      version: str(data.version),
      python: str(data.python),
      icrawler: str(data.icrawler),
      engines: Array.isArray(data.engines) ? data.engines.map((item) => String(item)) : [],
      maxLimit: num(data.max_limit),
      libraryCount: num(data.library_count),
    };
  }

  async startSearch(query: string, engine: string, limit: number): Promise<SearchJob> {
    const data = await this.request("POST", "/api/v1/search", { query, engine, limit });
    return parseSearchJob((data.job ?? {}) as Record<string, unknown>);
  }

  async search(id: string): Promise<SearchJob> {
    const data = await this.request("GET", `/api/v1/search/${id}`);
    return parseSearchJob((data.job ?? {}) as Record<string, unknown>);
  }

  async cancelSearch(id: string): Promise<SearchJob> {
    const data = await this.request("POST", `/api/v1/search/${id}/cancel`);
    return parseSearchJob((data.job ?? {}) as Record<string, unknown>);
  }

  async saveToLibrary(jobId: string, index: number): Promise<LibraryItem> {
    const data = await this.request("POST", "/api/v1/library", { job_id: jobId, index });
    return parseLibraryItem((data.item ?? {}) as Record<string, unknown>);
  }

  async library(): Promise<LibraryItem[]> {
    const data = await this.request("GET", "/api/v1/library");
    const items = Array.isArray(data.items) ? data.items : [];
    return items
      .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
      .map(parseLibraryItem);
  }

  async deleteItem(id: string): Promise<void> {
    await this.request("DELETE", `/api/v1/library/${id}`);
  }
}

export function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${Math.round(value / 1024)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

export function formatDimensions(width: number | null, height: number | null): string {
  if (width === null || height === null) return "";
  return `${width} × ${height}`;
}
