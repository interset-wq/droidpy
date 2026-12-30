import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Image,
  Modal,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import { StatusBar } from "expo-status-bar";
import { SafeAreaProvider, SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";

import Icrawler from "./src/native";
import {
  ApiException,
  CoreHealth,
  LibraryItem,
  PicPocketApi,
  SearchImage,
  SearchJob,
  formatBytes,
  formatDimensions,
  isActive,
} from "./src/api";

const colors = {
  background: "#07141B",
  surface: "#0E202A",
  surfaceHigh: "#152B37",
  surfaceTop: "#1B3442",
  outline: "#28485A",
  accent: "#4DD7C4",
  coral: "#FF8E6B",
  text: "#F2FAFD",
  muted: "#9DB8C6",
  danger: "#FF6B6B",
};

const SUGGESTIONS = ["mountain sunrise", "cat", "cherry blossom", "starry sky"];

type Session = { api: PicPocketApi; health: CoreHealth };

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function BootScreen({ error, onRetry }: { error?: string; onRetry: () => void }) {
  return (
    <View style={styles.boot}>
      <Text style={styles.brand}>PicPocket</Text>
      <Text style={styles.tagline}>icrawler in your pocket</Text>
      {error ? (
        <>
          <Text style={styles.errorText}>{error}</Text>
          <TouchableOpacity style={styles.primaryButton} onPress={onRetry}>
            <Text style={styles.primaryButtonText}>Retry</Text>
          </TouchableOpacity>
        </>
      ) : (
        <>
          <ActivityIndicator color={colors.accent} size="large" />
          <Text style={styles.muted}>Starting icrawler_core…</Text>
        </>
      )}
    </View>
  );
}

function ImageTile({
  uri,
  headers,
  saved,
  onPress,
  label,
}: {
  uri: string;
  headers: Record<string, string>;
  saved?: boolean;
  onPress: () => void;
  label?: string;
}) {
  return (
    <TouchableOpacity style={styles.tile} onPress={onPress} activeOpacity={0.8}>
      <Image source={{ uri, headers }} style={styles.tileImage} resizeMode="cover" />
      {saved ? <Text style={styles.badge}>SAVED</Text> : null}
      {label ? <Text style={styles.tileLabel}>{label}</Text> : null}
    </TouchableOpacity>
  );
}

function DiscoverTab({
  session,
  onSaved,
  refreshKey,
}: {
  session: Session;
  onSaved: () => void;
  refreshKey: number;
}) {
  const { api } = session;
  const [query, setQuery] = useState("");
  const [engine, setEngine] = useState<"bing" | "baidu">("bing");
  const [limit, setLimit] = useState(24);
  const [starting, setStarting] = useState(false);
  const [job, setJob] = useState<SearchJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [viewer, setViewer] = useState<SearchImage | null>(null);
  const [saving, setSaving] = useState(false);
  const insets = useSafeAreaInsets();
  const pollTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const foregroundJob = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      if (pollTimer.current) clearTimeout(pollTimer.current);
      if (foregroundJob.current) {
        foregroundJob.current = null;
        Icrawler.stopForeground().catch(() => undefined);
      }
    };
  }, []);

  useEffect(() => {
    if (!job || !isActive(job)) {
      if (foregroundJob.current) {
        foregroundJob.current = null;
        Icrawler.stopForeground().catch(() => undefined);
      }
      return;
    }
    if (foregroundJob.current !== job.id) {
      foregroundJob.current = job.id;
      Icrawler.startForeground(
        job.id,
        `Searching ${job.query}`,
        `Looking for ${job.limit} images on ${job.engine}`,
      ).catch(() => undefined);
    }
  }, [job]);

  const poll = useCallback(
    async (id: string) => {
      try {
        const updated = await api.search(id);
        setJob((current) => (current && current.id === id ? updated : current));
        if (isActive(updated)) {
          pollTimer.current = setTimeout(() => {
            void poll(id);
          }, 800);
        }
      } catch (pollError) {
        setError(pollError instanceof Error ? pollError.message : String(pollError));
      }
    },
    [api],
  );

  async function submit(value?: string) {
    const text = (value ?? query).trim();
    if (!text || starting) return;
    if (pollTimer.current) clearTimeout(pollTimer.current);
    setStarting(true);
    setError(null);
    try {
      const started = await api.startSearch(text, engine, limit);
      setJob(started);
      setQuery(text);
      pollTimer.current = setTimeout(() => {
        void poll(started.id);
      }, 800);
    } catch (startError) {
      setError(startError instanceof Error ? startError.message : String(startError));
    } finally {
      setStarting(false);
    }
  }

  async function cancelActive() {
    if (!job || !isActive(job)) return;
    try {
      const cancelled = await api.cancelSearch(job.id);
      setJob(cancelled);
    } catch (cancelError) {
      setError(cancelError instanceof Error ? cancelError.message : String(cancelError));
    }
  }

  function clearResults() {
    if (pollTimer.current) clearTimeout(pollTimer.current);
    setJob(null);
    setError(null);
  }

  async function saveImage() {
    if (!job || !viewer || saving) return;
    setSaving(true);
    try {
      await api.saveToLibrary(job.id, viewer.index);
      setJob((current) =>
        current
          ? {
              ...current,
              images: current.images.map((image) =>
                image.index === viewer.index ? { ...image, saved: true } : image,
              ),
            }
          : current,
      );
      setViewer((current) => (current ? { ...current, saved: true } : current));
      onSaved();
    } catch (saveError) {
      Alert.alert("Save failed", saveError instanceof Error ? saveError.message : String(saveError));
    } finally {
      setSaving(false);
    }
  }

  const active = isActive(job);
  const progress =
    job && job.limit > 0 ? Math.min(100, Math.round((job.images.length / job.limit) * 100)) : 0;

  return (
    <ScrollView
      contentContainerStyle={[styles.tabContent, { paddingBottom: 104 + insets.bottom }]}
      keyboardShouldPersistTaps="handled"
    >
      <View style={styles.row}>
        <Text style={styles.sectionLabel}>What are you looking for?</Text>
        <Text style={styles.muted}>{refreshKey >= 0 ? `${limit} images` : ""}</Text>
      </View>
      <TextInput
        style={styles.input}
        placeholder="Search Bing or Baidu for images"
        placeholderTextColor="#6E8A99"
        value={query}
        onChangeText={setQuery}
        returnKeyType="search"
        onSubmitEditing={() => void submit()}
      />
      <View style={styles.row}>
        <TouchableOpacity
          style={[styles.chip, engine === "bing" && styles.chipActive]}
          onPress={() => setEngine("bing")}
        >
          <Text style={[styles.chipText, engine === "bing" && styles.chipTextActive]}>Bing</Text>
        </TouchableOpacity>
        <TouchableOpacity
          style={[styles.chip, engine === "baidu" && styles.chipActive]}
          onPress={() => setEngine("baidu")}
        >
          <Text style={[styles.chipText, engine === "baidu" && styles.chipTextActive]}>Baidu</Text>
        </TouchableOpacity>
        {[12, 24, 36, 48].map((value) => (
          <TouchableOpacity
            key={value}
            style={[styles.chip, limit === value && styles.chipActive]}
            onPress={() => setLimit(value)}
          >
            <Text style={[styles.chipText, limit === value && styles.chipTextActive]}>{value}</Text>
          </TouchableOpacity>
        ))}
      </View>
      <TouchableOpacity
        style={[styles.primaryButton, starting && styles.disabledButton]}
        onPress={() => void submit()}
        disabled={starting}
      >
        <Text style={styles.primaryButtonText}>{starting ? "Starting…" : "Search images"}</Text>
      </TouchableOpacity>

      {job ? (
        <View style={styles.statusCard}>
          <View style={styles.row}>
            <Text style={styles.statusTitle}>
              {active
                ? `Searching ${job.engine} for “${job.query}”…`
                : job.state === "cancelled"
                  ? "Search cancelled"
                  : job.state === "error"
                    ? "Search failed"
                    : "Search complete"}
            </Text>
            {active ? (
              <TouchableOpacity onPress={() => void cancelActive()}>
                <Text style={styles.linkDanger}>Cancel</Text>
              </TouchableOpacity>
            ) : (
              <TouchableOpacity onPress={clearResults}>
                <Text style={styles.link}>Clear</Text>
              </TouchableOpacity>
            )}
          </View>
          {active ? (
            <>
              <View style={styles.progressTrack}>
                <View style={[styles.progressFill, { width: `${progress}%` }]} />
              </View>
              <Text style={styles.muted}>
                {job.images.length} of {job.limit} images · {progress}%
              </Text>
            </>
          ) : null}
          {job.error ? <Text style={styles.errorText}>{job.error}</Text> : null}
          {job.state === "cancelled" ? (
            <Text style={styles.muted}>Showing {job.images.length} of {job.limit} images.</Text>
          ) : null}
        </View>
      ) : null}

      {error ? <Text style={styles.errorText}>{error}</Text> : null}

      {!job && !error ? (
        <View style={styles.heroCard}>
          <Text style={styles.heroTitle}>What are you looking for?</Text>
          <Text style={styles.muted}>
            Search Bing or Baidu for images, preview them full screen, and save the ones you like to
            your collection.
          </Text>
          <Text style={styles.sectionLabel}>TRY ONE OF THESE</Text>
          <View style={styles.suggestionWrap}>
            {SUGGESTIONS.map((item) => (
              <TouchableOpacity key={item} style={styles.chip} onPress={() => void submit(item)}>
                <Text style={styles.chipText}>{item}</Text>
              </TouchableOpacity>
            ))}
          </View>
        </View>
      ) : null}

      {job && job.images.length > 0 ? (
        <View style={styles.grid}>
          {job.images.map((image) => (
            <ImageTile
              key={`${job.id}-${image.index}`}
              uri={api.searchImageUrl(job.id, image.index)}
              headers={api.headers()}
              saved={image.saved}
              onPress={() => setViewer(image)}
            />
          ))}
        </View>
      ) : null}

      <Modal visible={viewer !== null} transparent animationType="fade" onRequestClose={() => setViewer(null)}>
        <View style={styles.viewerBackdrop}>
          <SafeAreaView
            style={[
              styles.viewerBody,
              { paddingTop: insets.top + 12, paddingBottom: insets.bottom + 12 },
            ]}
            edges={[]}
          >
            <View style={styles.viewerHeader}>
              <TouchableOpacity onPress={() => setViewer(null)}>
                <Text style={styles.link}>Close</Text>
              </TouchableOpacity>
              {viewer ? (
                <TouchableOpacity
                  style={[styles.saveButton, viewer.saved && styles.savedButton]}
                  onPress={() => void saveImage()}
                  disabled={viewer.saved || saving}
                >
                  <Text style={styles.saveButtonText}>
                    {viewer.saved ? "Saved" : saving ? "Saving…" : "Save to collection"}
                  </Text>
                </TouchableOpacity>
              ) : null}
            </View>
            {viewer && job ? (
              <>
                <Image
                  source={{ uri: api.searchImageUrl(job.id, viewer.index), headers: api.headers() }}
                  style={styles.viewerImage}
                  resizeMode="contain"
                />
                <Text style={styles.viewerMeta}>
                  {viewer.name} · {job.engine} · {formatDimensions(viewer.width, viewer.height)} ·{" "}
                  {formatBytes(viewer.bytes)}
                </Text>
              </>
            ) : null}
          </SafeAreaView>
        </View>
      </Modal>
    </ScrollView>
  );
}

function CollectionTab({ session, refreshKey }: { session: Session; refreshKey: number }) {
  const { api } = session;
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<LibraryItem | null>(null);
  const insets = useSafeAreaInsets();

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setItems(await api.library());
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : String(loadError));
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  async function share(item: LibraryItem) {
    try {
      const ok = await Icrawler.shareFile(item.name, item.mime, item.title || item.name);
      if (!ok) {
        Alert.alert("Share failed", "No app on this device can share files.");
      }
    } catch (shareError) {
      Alert.alert("Share failed", shareError instanceof Error ? shareError.message : String(shareError));
    }
  }

  function confirmRemove(item: LibraryItem) {
    Alert.alert("Remove from collection?", item.title || item.name, [
      { text: "Cancel", style: "cancel" },
      {
        text: "Remove",
        style: "destructive",
        onPress: async () => {
          try {
            await api.deleteItem(item.id);
            setSelected(null);
            await load();
          } catch (removeError) {
            Alert.alert(
              "Remove failed",
              removeError instanceof Error ? removeError.message : String(removeError),
            );
          }
        },
      },
    ]);
  }

  if (loading && items.length === 0) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={colors.accent} />
      </View>
    );
  }

  return (
    <ScrollView contentContainerStyle={[styles.tabContent, { paddingBottom: 104 + insets.bottom }]}>
      <Text style={styles.sectionTitle}>Collection</Text>
      <Text style={styles.muted}>
        {items.length > 0 ? `${items.length} saved image${items.length === 1 ? "" : "s"}` : "Nothing saved yet"}
      </Text>
      {error ? <Text style={styles.errorText}>{error}</Text> : null}
      {items.length === 0 && !error ? (
        <View style={styles.heroCard}>
          <Text style={styles.heroTitle}>Nothing saved yet</Text>
          <Text style={styles.muted}>Save images from Discover to find them here.</Text>
        </View>
      ) : null}
      <View style={styles.grid}>
        {items.map((item) => (
          <ImageTile
            key={item.id}
            uri={api.libraryImageUrl(item.id)}
            headers={api.headers()}
            onPress={() => setSelected(item)}
            label={formatDimensions(item.width, item.height)}
          />
        ))}
      </View>

      <Modal visible={selected !== null} transparent animationType="fade" onRequestClose={() => setSelected(null)}>
        <View style={styles.viewerBackdrop}>
          <SafeAreaView
            style={[
              styles.viewerBody,
              { paddingTop: insets.top + 12, paddingBottom: insets.bottom + 12 },
            ]}
            edges={[]}
          >
            <View style={styles.viewerHeader}>
              <TouchableOpacity onPress={() => setSelected(null)}>
                <Text style={styles.link}>Close</Text>
              </TouchableOpacity>
              {selected ? (
                <View style={styles.row}>
                  <TouchableOpacity
                    style={styles.smallButton}
                    onPress={() => void share(selected)}
                  >
                    <Text style={styles.smallButtonText}>Share</Text>
                  </TouchableOpacity>
                  <TouchableOpacity
                    style={[styles.smallButton, styles.dangerButton]}
                    onPress={() => confirmRemove(selected)}
                  >
                    <Text style={[styles.smallButtonText, styles.dangerText]}>Remove</Text>
                  </TouchableOpacity>
                </View>
              ) : null}
            </View>
            {selected ? (
              <>
                <Image
                  source={{ uri: api.libraryImageUrl(selected.id), headers: api.headers() }}
                  style={styles.viewerImage}
                  resizeMode="contain"
                />
                <Text style={styles.viewerMeta}>
                  {selected.title || selected.name} · {selected.engine} ·{" "}
                  {formatDimensions(selected.width, selected.height)} · {formatBytes(selected.bytes)}
                </Text>
              </>
            ) : null}
          </SafeAreaView>
        </View>
      </Modal>
    </ScrollView>
  );
}

function HomeShell({ session }: { session: Session }) {
  const [tab, setTab] = useState<"discover" | "collection">("discover");
  const [collectionVersion, setCollectionVersion] = useState(0);
  const insets = useSafeAreaInsets();

  useEffect(() => {
    return () => {
      Icrawler.stopForeground().catch(() => undefined);
    };
  }, []);

  function showAbout() {
    const { health } = session;
    Alert.alert(
      "About PicPocket",
      `icrawler_core ${health.version}\nicrawler ${health.icrawler}\nPython ${health.python}\n` +
        `Engines: ${health.engines.join(", ")}\nMax results: ${health.maxLimit} per search\n\n` +
        "Images come from public Bing/Baidu results and belong to their owners.",
    );
  }

  return (
    <SafeAreaView style={styles.safeArea} edges={["top", "left", "right"]}>
      <View style={styles.header}>
        <View>
          <Text style={styles.brandSmall}>PicPocket</Text>
          <Text style={styles.taglineSmall}>icrawler in your pocket</Text>
        </View>
        <TouchableOpacity onPress={showAbout} style={styles.aboutButton}>
          <Text style={styles.link}>About</Text>
        </TouchableOpacity>
      </View>
      <View style={styles.flex}>{tab === "discover" ? (
        <DiscoverTab
          session={session}
          refreshKey={collectionVersion}
          onSaved={() => setCollectionVersion((value) => value + 1)}
        />
      ) : (
        <CollectionTab session={session} refreshKey={collectionVersion} />
      )}</View>
      <View style={[styles.tabBar, { paddingBottom: insets.bottom + 10 }]}>
        <TouchableOpacity style={styles.tabButton} onPress={() => setTab("discover")}>
          <Text style={[styles.tabText, tab === "discover" && styles.tabTextActive]}>Discover</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.tabButton} onPress={() => setTab("collection")}>
          <Text style={[styles.tabText, tab === "collection" && styles.tabTextActive]}>Collection</Text>
        </TouchableOpacity>
      </View>
    </SafeAreaView>
  );
}

function PicPocketApp() {
  const [attempt, setAttempt] = useState(0);
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState<string | undefined>(undefined);

  useEffect(() => {
    let cancelled = false;
    async function boot() {
      setSession(null);
      setError(undefined);
      try {
        const started = await Icrawler.startCore();
        const api = new PicPocketApi(started.port, started.token);
        let health: CoreHealth | null = null;
        let lastError: unknown = null;
        for (let i = 0; i < 30; i += 1) {
          try {
            health = await api.health();
            break;
          } catch (healthError) {
            lastError = healthError;
            await sleep(1000);
          }
        }
        if (!health) {
          throw lastError instanceof Error
            ? lastError
            : new ApiException(0, "The local service did not become ready.");
        }
        if (!cancelled) setSession({ api, health });
      } catch (bootError) {
        if (!cancelled) setError(bootError instanceof Error ? bootError.message : String(bootError));
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  if (session) return <HomeShell session={session} />;
  return <BootScreen error={error} onRetry={() => setAttempt((value) => value + 1)} />;
}

export default function App() {
  return (
    <SafeAreaProvider>
      <StatusBar style="light" />
      <PicPocketApp />
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  safeArea: { flex: 1, backgroundColor: colors.background },
  flex: { flex: 1 },
  boot: {
    flex: 1,
    backgroundColor: colors.background,
    alignItems: "center",
    justifyContent: "center",
    padding: 32,
    gap: 14,
  },
  brand: { color: colors.text, fontSize: 34, fontWeight: "800" },
  brandSmall: { color: colors.text, fontSize: 22, fontWeight: "800" },
  tagline: { color: colors.muted, fontSize: 15 },
  taglineSmall: { color: colors.muted, fontSize: 12 },
  header: {
    paddingHorizontal: 20,
    paddingVertical: 12,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  aboutButton: { paddingHorizontal: 14, paddingVertical: 8, borderRadius: 14, backgroundColor: colors.surfaceHigh },
  tabContent: { padding: 16, paddingBottom: 100, gap: 12 },
  row: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" },
  sectionLabel: { color: colors.muted, fontSize: 12, fontWeight: "700", letterSpacing: 0.6, textTransform: "uppercase" },
  sectionTitle: { color: colors.text, fontSize: 24, fontWeight: "800" },
  muted: { color: colors.muted, fontSize: 13 },
  text: { color: colors.text, fontSize: 14 },
  input: {
    backgroundColor: colors.surfaceHigh,
    borderColor: colors.outline,
    borderWidth: 1,
    borderRadius: 16,
    paddingHorizontal: 16,
    paddingVertical: 14,
    color: colors.text,
    fontSize: 15,
  },
  chip: {
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: colors.outline,
    backgroundColor: colors.surface,
  },
  chipActive: { borderColor: colors.accent, backgroundColor: "rgba(77,215,196,0.16)" },
  chipText: { color: colors.muted, fontWeight: "600" },
  chipTextActive: { color: colors.accent },
  suggestionWrap: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  primaryButton: {
    backgroundColor: colors.accent,
    borderRadius: 16,
    paddingVertical: 15,
    alignItems: "center",
  },
  disabledButton: { opacity: 0.6 },
  primaryButtonText: { color: "#04211D", fontWeight: "800", fontSize: 15 },
  errorText: { color: colors.danger, fontSize: 13 },
  statusCard: {
    backgroundColor: colors.surface,
    borderRadius: 18,
    padding: 16,
    borderWidth: 1,
    borderColor: colors.outline,
    gap: 10,
  },
  statusTitle: { color: colors.text, fontWeight: "700", flex: 1 },
  progressTrack: { height: 6, borderRadius: 3, backgroundColor: colors.surfaceTop, overflow: "hidden" },
  progressFill: { height: 6, backgroundColor: colors.accent },
  link: { color: colors.accent, fontWeight: "700" },
  linkDanger: { color: colors.danger, fontWeight: "700" },
  heroCard: {
    backgroundColor: colors.surface,
    borderRadius: 22,
    padding: 20,
    borderWidth: 1,
    borderColor: colors.outline,
    gap: 12,
  },
  heroTitle: { color: colors.text, fontSize: 20, fontWeight: "800" },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  tile: {
    width: "31.5%",
    aspectRatio: 1,
    borderRadius: 12,
    overflow: "hidden",
    backgroundColor: colors.surfaceHigh,
  },
  tileImage: { width: "100%", height: "100%" },
  badge: {
    position: "absolute",
    top: 6,
    right: 6,
    backgroundColor: colors.accent,
    color: "#04211D",
    fontSize: 9,
    fontWeight: "800",
    paddingHorizontal: 5,
    paddingVertical: 2,
    borderRadius: 5,
  },
  tileLabel: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: "rgba(0,0,0,0.55)",
    color: colors.text,
    fontSize: 10,
    paddingHorizontal: 5,
    paddingVertical: 3,
  },
  viewerBackdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.94)" },
  viewerBody: { flex: 1, padding: 16, gap: 12 },
  viewerHeader: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  viewerImage: { flex: 1, width: "100%" },
  viewerMeta: { color: colors.muted, fontSize: 13, textAlign: "center" },
  saveButton: {
    backgroundColor: colors.accent,
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 12,
  },
  savedButton: { backgroundColor: colors.surfaceHigh },
  saveButtonText: { color: "#04211D", fontWeight: "800" },
  smallButton: {
    backgroundColor: colors.surfaceHigh,
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.outline,
  },
  dangerButton: { borderColor: colors.danger },
  smallButtonText: { color: colors.text, fontWeight: "700" },
  dangerText: { color: colors.danger },
  tabBar: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: 0,
    flexDirection: "row",
    backgroundColor: colors.surface,
    borderTopColor: colors.outline,
    borderTopWidth: 1,
    paddingVertical: 10,
  },
  tabButton: { flex: 1, alignItems: "center", paddingVertical: 8 },
  tabText: { color: colors.muted, fontWeight: "600" },
  tabTextActive: { color: colors.accent, fontWeight: "800" },
  center: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: colors.background },
});
