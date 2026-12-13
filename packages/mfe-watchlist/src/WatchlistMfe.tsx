import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Modal,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";

export interface WatchlistQuote {
  ticker: string;
  price: number;
  volume: number;
  change_pct: number;
  updated_at: string;
}

export interface TopMover {
  ticker: string;
  price: number;
  change_pct: number;
  direction: "gainer" | "loser";
}

export interface WatchlistApiResponse {
  quotes: WatchlistQuote[];
  top_movers: TopMover[];
  cache_status: "HIT" | "MISS";
  cache_latency_ms: number;
}

export type AlertConditionType =
  | "PRICE_ABOVE"
  | "PRICE_BELOW"
  | "VOLUME_SPIKE"
  | "NEWS_DIP_RISK";

export interface NewsIngestResult {
  status: string;
  dip_risk_score: number;
  predicted_direction: "up" | "flat" | "down";
  reason: string;
  analyzer_source: "groq" | "fallback";
  published_to_bus: boolean;
  news: {
    ticker: string;
    headline: string;
    sentiment: "positive" | "neutral" | "negative";
    published_at: string;
  };
}

export interface AlertRule {
  id: number;
  ticker: string;
  condition_type: AlertConditionType;
  target_value: number;
  is_active: boolean;
  triggered_at: string | null;
  created_at: string;
}

export interface CacheStatusInfo {
  status: "HIT" | "MISS";
  latencyMs: number;
}

export interface WatchlistMfeProps {
  bffUrl: string;
  refreshTrigger?: number;
  onCacheStatusChange?: (info: CacheStatusInfo) => void;
}

const NSE_TICKERS = new Set(["RELIANCE", "TCS", "INFY", "HDFCBANK"]);
const MONO_FONT = Platform.select({
  ios: "Menlo",
  android: "monospace",
  default: "monospace",
});

const COLORS = {
  surface: "#06110C",
  surfaceLowest: "#040B08",
  surfaceLow: "#0B1A13",
  surfaceCard: "#10221A",
  surfaceHigh: "#162B22",
  outlineVariant: "#243D32",
  onSurface: "#E2EFE9",
  onSurfaceVariant: "#B6CEC3",
  primary: "#B4C5FF",
  primaryContainer: "#2563EB",
  onPrimaryContainer: "#EEEFFF",
  gain: "#34D399",
  gainContainer: "#064E3B",
  onGainContainer: "#A7F3D0",
  loss: "#FB7185",
  lossContainer: "#4C0519",
  onLossContainer: "#FECDD3",
  warning: "#FBBF24",
  warningContainer: "#451A03",
  onWarningContainer: "#FDE68A",
};

function formatVolume(volume: number): string {
  if (volume >= 1_000_000) {
    return `${(volume / 1_000_000).toFixed(1)}M`;
  }
  if (volume >= 1_000) {
    return `${(volume / 1_000).toFixed(1)}K`;
  }
  return String(volume);
}

function formatPrice(price: number): string {
  return `$${price.toFixed(2)}`;
}

function formatDelta(changePct: number): string {
  const sign = changePct >= 0 ? "+" : "";
  return `${sign}${changePct.toFixed(2)}%`;
}

function formatConditionBadge(rule: AlertRule): string {
  if (rule.condition_type === "PRICE_ABOVE") {
    return `Price ≥ ${formatPrice(rule.target_value)}`;
  }
  if (rule.condition_type === "PRICE_BELOW") {
    return `Price ≤ ${formatPrice(rule.target_value)}`;
  }
  if (rule.condition_type === "NEWS_DIP_RISK") {
    return `Dip Risk ≥ ${(rule.target_value * 100).toFixed(0)}%`;
  }
  return `Vol ≥ ${formatVolume(rule.target_value)}`;
}

export function WatchlistMfe({
  bffUrl,
  refreshTrigger = 0,
  onCacheStatusChange,
}: WatchlistMfeProps): React.ReactElement {
  const [quotes, setQuotes] = useState<WatchlistQuote[]>([]);
  const [topMovers, setTopMovers] = useState<TopMover[]>([]);
  const [alerts, setAlerts] = useState<AlertRule[]>([]);
  const [cacheInfo, setCacheInfo] = useState<CacheStatusInfo | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [modalVisible, setModalVisible] = useState<boolean>(false);
  const [selectedTicker, setSelectedTicker] = useState<string>("AAPL");
  const [conditionType, setConditionType] = useState<AlertConditionType>("PRICE_ABOVE");
  const [thresholdInput, setThresholdInput] = useState<string>("235.00");
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [modalError, setModalError] = useState<string | null>(null);

  const [newsTicker, setNewsTicker] = useState<string>("AAPL");
  const [newsHeadline, setNewsHeadline] = useState<string>(
    "AAPL warns on supply chain delays and cuts Q4 shipment guidance",
  );
  const [newsSubmitting, setNewsSubmitting] = useState<boolean>(false);
  const [newsError, setNewsError] = useState<string | null>(null);
  const [newsResult, setNewsResult] = useState<NewsIngestResult | null>(null);

  const fetchWatchlistAndAlerts = useCallback(async () => {
    try {
      const [watchlistRes, alertsRes] = await Promise.all([
        fetch(`${bffUrl}/api/v1/watchlist`),
        fetch(`${bffUrl}/api/v1/alerts`),
      ]);

      if (!watchlistRes.ok) {
        throw new Error(`Watchlist request failed (${watchlistRes.status})`);
      }
      if (!alertsRes.ok) {
        throw new Error(`Alerts request failed (${alertsRes.status})`);
      }

      const watchlistData = (await watchlistRes.json()) as WatchlistApiResponse;
      const alertsData = (await alertsRes.json()) as AlertRule[];

      const headerStatus = watchlistRes.headers.get("X-Cache");
      const headerLatency = watchlistRes.headers.get("X-Cache-Latency-Ms");
      const status: "HIT" | "MISS" =
        headerStatus === "HIT" || headerStatus === "MISS"
          ? headerStatus
          : watchlistData.cache_status;
      const parsedLatency = headerLatency ? Number.parseFloat(headerLatency) : Number.NaN;
      const latencyMs = Number.isFinite(parsedLatency)
        ? parsedLatency
        : watchlistData.cache_latency_ms;

      const nextCacheInfo = { status, latencyMs };
      setQuotes(watchlistData.quotes);
      setTopMovers(watchlistData.top_movers);
      setAlerts(alertsData);
      setCacheInfo(nextCacheInfo);
      onCacheStatusChange?.(nextCacheInfo);
      setError(null);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to load watchlist";
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [bffUrl, onCacheStatusChange]);

  useEffect(() => {
    void fetchWatchlistAndAlerts();
    const timer = setInterval(() => {
      void fetchWatchlistAndAlerts();
    }, 3000);
    return () => clearInterval(timer);
  }, [fetchWatchlistAndAlerts]);

  useEffect(() => {
    if (refreshTrigger > 0) {
      void fetchWatchlistAndAlerts();
    }
  }, [refreshTrigger, fetchWatchlistAndAlerts]);

  const openModalForTicker = (ticker: string, currentPrice?: number) => {
    const resolvedPrice =
      currentPrice ?? quotes.find((q) => q.ticker === ticker)?.price ?? 230;
    setSelectedTicker(ticker);
    setConditionType("PRICE_ABOVE");
    setThresholdInput((resolvedPrice * 1.02).toFixed(2));
    setModalError(null);
    setModalVisible(true);
  };

  const handleSelectCondition = (nextType: AlertConditionType) => {
    setConditionType(nextType);
    const currentQuote = quotes.find((q) => q.ticker === selectedTicker);
    if (nextType === "NEWS_DIP_RISK") {
      setThresholdInput("0.70");
    } else if (nextType === "VOLUME_SPIKE") {
      const baseVol = currentQuote?.volume ?? 25_000_000;
      setThresholdInput(String(Math.round(baseVol * 1.5)));
    } else if (nextType === "PRICE_BELOW") {
      const basePrice = currentQuote?.price ?? 135;
      setThresholdInput((basePrice * 0.96).toFixed(2));
    } else {
      const basePrice = currentQuote?.price ?? 230;
      setThresholdInput((basePrice * 1.02).toFixed(2));
    }
  };

  const handleSaveAlert = async () => {
    const parsed = Number.parseFloat(thresholdInput.trim());
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setModalError("Enter a valid positive threshold value.");
      return;
    }
    if (conditionType === "NEWS_DIP_RISK" && parsed > 1.0) {
      setModalError("Dip risk threshold must be between 0.01 and 1.00 (e.g. 0.70).");
      return;
    }

    setSubmitting(true);
    setModalError(null);
    try {
      const response = await fetch(`${bffUrl}/api/v1/alerts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ticker: selectedTicker,
          condition_type: conditionType,
          target_value: parsed,
        }),
      });
      if (!response.ok) {
        const detail = await response.text();
        throw new Error(detail || `Failed to save alert (${response.status})`);
      }
      setModalVisible(false);
      await fetchWatchlistAndAlerts();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to save alert";
      setModalError(message);
    } finally {
      setSubmitting(false);
    }
  };

  const handleAnalyzeNews = async () => {
    const cleanedHeadline = newsHeadline.trim();
    if (cleanedHeadline.length < 5) {
      setNewsError("Enter a headline of at least 5 characters.");
      return;
    }

    setNewsSubmitting(true);
    setNewsError(null);
    try {
      const response = await fetch(`${bffUrl}/api/v1/news`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ticker: newsTicker,
          headline: cleanedHeadline,
        }),
      });
      if (!response.ok) {
        const detail = await response.text();
        throw new Error(detail || `News analysis failed (${response.status})`);
      }
      const data = (await response.json()) as NewsIngestResult;
      setNewsResult(data);
      await fetchWatchlistAndAlerts();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to analyze breaking news";
      setNewsError(message);
    } finally {
      setNewsSubmitting(false);
    }
  };

  if (loading && quotes.length === 0) {
    return (
      <View style={styles.centerBox}>
        <ActivityIndicator size="large" color={COLORS.gain} />
        <Text style={styles.mutedText}>Loading live watchlist...</Text>
      </View>
    );
  }

  const activeAlertsCount = alerts.filter((a) => a.is_active).length;

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.contentContainer}
      showsVerticalScrollIndicator={false}
    >
      {error ? (
        <View style={styles.errorBanner}>
          <Text style={styles.errorBannerText}>{error}</Text>
          <TouchableOpacity onPress={() => void fetchWatchlistAndAlerts()}>
            <Text style={styles.retryLink}>Retry</Text>
          </TouchableOpacity>
        </View>
      ) : null}

      {/* Top Movers Strip */}
      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <Text style={styles.sectionTitle}>Top Movers</Text>
          <View style={styles.cacheChip}>
            <Text style={styles.cacheChipText}>
              {cacheInfo
                ? `⚡ Redis ${cacheInfo.status}: ${cacheInfo.latencyMs}ms`
                : "24H Delta"}
            </Text>
          </View>
        </View>

        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={styles.moversRow}
        >
          {topMovers.map((mover) => {
            const isGain = mover.change_pct >= 0;
            return (
              <TouchableOpacity
                key={`${mover.direction}-${mover.ticker}`}
                style={styles.moverCard}
                onPress={() => openModalForTicker(mover.ticker, mover.price)}
                activeOpacity={0.85}
              >
                <View style={styles.moverHeader}>
                  <Text style={styles.tickerText}>{mover.ticker}</Text>
                  <View
                    style={[
                      styles.deltaBadge,
                      isGain ? styles.gainBadge : styles.lossBadge,
                    ]}
                  >
                    <Text
                      style={[
                        styles.deltaBadgeText,
                        isGain ? styles.gainBadgeText : styles.lossBadgeText,
                      ]}
                    >
                      {formatDelta(mover.change_pct)}
                    </Text>
                  </View>
                </View>
                <Text style={styles.monoPrice}>{formatPrice(mover.price)}</Text>
              </TouchableOpacity>
            );
          })}
        </ScrollView>
      </View>

      {/* Watchlist Tickers */}
      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <Text style={styles.sectionTitle}>Watchlist</Text>
          <Text style={styles.mutedText}>{quotes.length} Tickers</Text>
        </View>

        <View style={styles.stackGapSm}>
          {quotes.map((item) => {
            const isGain = item.change_pct >= 0;
            const exchange = NSE_TICKERS.has(item.ticker) ? "NSE" : "NASDAQ";
            const hasActiveAlert = alerts.some(
              (a) => a.ticker === item.ticker && a.is_active,
            );
            return (
              <View key={item.ticker} style={styles.watchlistCard}>
                <View style={styles.watchlistLeft}>
                  <View style={styles.tickerRow}>
                    <Text style={styles.tickerText}>{item.ticker}</Text>
                    <Text style={styles.exchangeText}>{exchange}</Text>
                  </View>
                  <Text style={styles.volumeText}>
                    Vol {formatVolume(item.volume)}
                  </Text>
                </View>

                <View style={styles.watchlistRight}>
                  <Text style={styles.monoPrice}>{formatPrice(item.price)}</Text>
                  <View
                    style={[
                      styles.deltaBadge,
                      isGain ? styles.gainBadge : styles.lossBadge,
                    ]}
                  >
                    <Text
                      style={[
                        styles.deltaBadgeText,
                        isGain ? styles.gainBadgeText : styles.lossBadgeText,
                      ]}
                    >
                      {formatDelta(item.change_pct)}
                    </Text>
                  </View>
                </View>

                <TouchableOpacity
                  style={[
                    styles.bellButton,
                    hasActiveAlert ? styles.bellButtonActive : null,
                  ]}
                  onPress={() => openModalForTicker(item.ticker, item.price)}
                  accessibilityLabel={`Set price alert for ${item.ticker}`}
                >
                  <Text
                    style={[
                      styles.bellIconText,
                      hasActiveAlert ? styles.bellIconActiveText : null,
                    ]}
                  >
                    🔔
                  </Text>
                </TouchableOpacity>
              </View>
            );
          })}
        </View>
      </View>

      {/* Active Alerts List */}
      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <View style={styles.alertsTitleGroup}>
            <Text style={styles.sectionTitle}>Active Alerts</Text>
            <View style={styles.countBadge}>
              <Text style={styles.countBadgeText}>{activeAlertsCount}</Text>
            </View>
          </View>

          <TouchableOpacity
            style={styles.setAlertButton}
            onPress={() => openModalForTicker(quotes[0]?.ticker ?? "AAPL")}
            activeOpacity={0.85}
          >
            <Text style={styles.setAlertButtonText}>+ Set Alert</Text>
          </TouchableOpacity>
        </View>

        {alerts.length === 0 ? (
          <View style={styles.emptyCard}>
            <Text style={styles.mutedText}>
              No alert rules configured yet. Tap a bell icon or Set Alert.
            </Text>
          </View>
        ) : (
          <View style={styles.stackGapSm}>
            {alerts.map((rule) => (
              <View key={rule.id} style={styles.alertCard}>
                <View style={styles.alertInfo}>
                  <View style={styles.tickerRow}>
                    <Text style={styles.tickerText}>{rule.ticker}</Text>
                    <View
                      style={[
                        styles.deltaBadge,
                        rule.condition_type === "VOLUME_SPIKE"
                          ? styles.warningBadge
                          : rule.condition_type === "NEWS_DIP_RISK"
                            ? styles.lossBadge
                            : styles.gainBadge,
                      ]}
                    >
                      <Text
                        style={[
                          styles.deltaBadgeText,
                          rule.condition_type === "VOLUME_SPIKE"
                            ? styles.warningBadgeText
                            : rule.condition_type === "NEWS_DIP_RISK"
                              ? styles.lossBadgeText
                              : styles.gainBadgeText,
                        ]}
                      >
                        {formatConditionBadge(rule)}
                      </Text>
                    </View>
                  </View>
                  <Text style={styles.mutedText}>
                    {rule.is_active
                      ? "CDC + WebSocket push active"
                      : `Triggered${rule.triggered_at ? ` · ${new Date(rule.triggered_at).toLocaleTimeString()}` : ""}`}
                  </Text>
                </View>

                <View
                  style={[
                    styles.statusPill,
                    rule.is_active ? styles.gainBadge : styles.lossBadge,
                  ]}
                >
                  <Text
                    style={[
                      styles.deltaBadgeText,
                      rule.is_active ? styles.gainBadgeText : styles.lossBadgeText,
                    ]}
                  >
                    {rule.is_active ? "LIVE" : "FIRED"}
                  </Text>
                </View>
              </View>
            ))}
          </View>
        )}
      </View>

      {/* Breaking News AI Predictor */}
      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <Text style={styles.sectionTitle}>Breaking News AI Predictor</Text>
          <View style={styles.cacheChip}>
            <Text style={styles.cacheChipText}>Groq gpt-oss-120b</Text>
          </View>
        </View>

        <View style={styles.newsPredictorCard}>
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={styles.tickerChipsRow}
          >
            {quotes.map((q) => {
              const active = q.ticker === newsTicker;
              return (
                <TouchableOpacity
                  key={`news-${q.ticker}`}
                  style={[styles.tickerChip, active && styles.tickerChipActive]}
                  onPress={() => {
                    setNewsTicker(q.ticker);
                    setNewsHeadline(
                      `${q.ticker} faces regulatory probe and warns on near-term margin pressure`,
                    );
                  }}
                >
                  <Text
                    style={[
                      styles.tickerChipText,
                      active && styles.tickerChipTextActive,
                    ]}
                  >
                    {q.ticker}
                  </Text>
                </TouchableOpacity>
              );
            })}
          </ScrollView>

          <TextInput
            style={styles.newsInput}
            value={newsHeadline}
            onChangeText={setNewsHeadline}
            placeholder="Enter breaking news headline..."
            placeholderTextColor={COLORS.onSurfaceVariant}
            multiline
          />

          {newsError ? (
            <Text style={styles.modalErrorText}>{newsError}</Text>
          ) : null}

          <View style={styles.newsActionRow}>
            <Text style={styles.mutedText}>
              Predicts dip risk before price drops
            </Text>
            <TouchableOpacity
              style={styles.setAlertButton}
              onPress={() => void handleAnalyzeNews()}
              disabled={newsSubmitting}
              activeOpacity={0.85}
            >
              <Text style={styles.setAlertButtonText}>
                {newsSubmitting ? "Analyzing..." : "Analyze & Publish"}
              </Text>
            </TouchableOpacity>
          </View>

          {newsResult ? (
            <View style={styles.newsResultBox}>
              <View style={styles.newsResultHeader}>
                <Text style={styles.tickerText}>
                  {newsResult.news.ticker} · {(newsResult.dip_risk_score * 100).toFixed(0)}% Dip Risk
                </Text>
                <View
                  style={[
                    styles.deltaBadge,
                    newsResult.dip_risk_score >= 0.6
                      ? styles.lossBadge
                      : styles.gainBadge,
                  ]}
                >
                  <Text
                    style={[
                      styles.deltaBadgeText,
                      newsResult.dip_risk_score >= 0.6
                        ? styles.lossBadgeText
                        : styles.gainBadgeText,
                    ]}
                  >
                    {newsResult.analyzer_source === "groq" ? "GROQ AI" : "FALLBACK"}
                  </Text>
                </View>
              </View>
              <Text style={styles.mutedText}>{newsResult.reason}</Text>
            </View>
          ) : null}
        </View>
      </View>

      {/* Set Price/Volume/News Alert Modal */}
      <Modal
        visible={modalVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setModalVisible(false)}
      >
        <View style={styles.modalBackdrop}>
          <View style={styles.modalCard}>
            <View style={styles.modalHeader}>
              <View>
                <Text style={styles.modalTitle}>Set Price/Volume Alert</Text>
                <Text style={styles.mutedText}>
                  Configuring alert for{" "}
                  <Text style={styles.modalTickerHighlight}>{selectedTicker}</Text>
                </Text>
              </View>
              <TouchableOpacity
                style={styles.closeButton}
                onPress={() => setModalVisible(false)}
              >
                <Text style={styles.closeButtonText}>✕</Text>
              </TouchableOpacity>
            </View>

            {/* Ticker Quick Selector */}
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              contentContainerStyle={styles.tickerChipsRow}
            >
              {quotes.map((q) => {
                const active = q.ticker === selectedTicker;
                return (
                  <TouchableOpacity
                    key={q.ticker}
                    style={[styles.tickerChip, active && styles.tickerChipActive]}
                    onPress={() => {
                      setSelectedTicker(q.ticker);
                      if (
                        conditionType !== "VOLUME_SPIKE" &&
                        conditionType !== "NEWS_DIP_RISK"
                      ) {
                        setThresholdInput(
                          (
                            q.price *
                            (conditionType === "PRICE_BELOW" ? 0.96 : 1.02)
                          ).toFixed(2),
                        );
                      }
                    }}
                  >
                    <Text
                      style={[
                        styles.tickerChipText,
                        active && styles.tickerChipTextActive,
                      ]}
                    >
                      {q.ticker}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </ScrollView>

            {/* Condition Type Segmented Tabs */}
            <View style={styles.segmentedTabs}>
              {(
                [
                  { key: "PRICE_ABOVE", label: "Price Above" },
                  { key: "PRICE_BELOW", label: "Price Below" },
                  { key: "VOLUME_SPIKE", label: "Vol Spike" },
                  { key: "NEWS_DIP_RISK", label: "News Dip" },
                ] as const
              ).map((tab) => {
                const active = conditionType === tab.key;
                return (
                  <TouchableOpacity
                    key={tab.key}
                    style={[styles.segmentTab, active && styles.segmentTabActive]}
                    onPress={() => handleSelectCondition(tab.key)}
                  >
                    <Text
                      style={[
                        styles.segmentTabText,
                        active && styles.segmentTabTextActive,
                      ]}
                    >
                      {tab.label}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>

            {/* Threshold Input */}
            <View style={styles.inputGroup}>
              <Text style={styles.inputLabel}>
                {conditionType === "NEWS_DIP_RISK"
                  ? "Dip Risk Score Threshold (0.10 – 1.00)"
                  : conditionType === "VOLUME_SPIKE"
                    ? "Volume Threshold (Shares)"
                    : conditionType === "PRICE_BELOW"
                      ? "Target Price (Drops Below $)"
                      : "Target Price (Crosses Above $)"}
              </Text>
              <TextInput
                style={styles.input}
                value={thresholdInput}
                onChangeText={setThresholdInput}
                keyboardType="decimal-pad"
                placeholder="235.00"
                placeholderTextColor={COLORS.onSurfaceVariant}
              />
            </View>

            {modalError ? (
              <Text style={styles.modalErrorText}>{modalError}</Text>
            ) : null}

            <View style={styles.modalActions}>
              <TouchableOpacity
                style={styles.cancelButton}
                onPress={() => setModalVisible(false)}
                disabled={submitting}
              >
                <Text style={styles.cancelButtonText}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={styles.saveButton}
                onPress={() => void handleSaveAlert()}
                disabled={submitting}
              >
                <Text style={styles.saveButtonText}>
                  {submitting ? "Saving..." : "Save Alert"}
                </Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: COLORS.surface,
  },
  contentContainer: {
    padding: 16,
    paddingBottom: 32,
    gap: 24,
  },
  centerBox: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    padding: 24,
    gap: 12,
    backgroundColor: COLORS.surface,
  },
  errorBanner: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.lossContainer,
    borderWidth: 1,
    borderColor: COLORS.loss,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  errorBannerText: {
    color: COLORS.onLossContainer,
    fontSize: 12,
    flex: 1,
  },
  retryLink: {
    color: COLORS.onLossContainer,
    fontWeight: "700",
    fontSize: 12,
  },
  section: {
    gap: 12,
  },
  sectionHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  sectionTitle: {
    color: COLORS.onSurface,
    fontSize: 18,
    fontWeight: "700",
  },
  mutedText: {
    color: COLORS.onSurfaceVariant,
    fontSize: 12,
  },
  cacheChip: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 9999,
    backgroundColor: COLORS.surfaceHigh,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
  },
  cacheChipText: {
    color: COLORS.primary,
    fontFamily: MONO_FONT,
    fontSize: 11,
    fontWeight: "600",
  },
  moversRow: {
    gap: 12,
    paddingBottom: 4,
  },
  moverCard: {
    width: 156,
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceCard,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    justifyContent: "space-between",
    gap: 10,
  },
  moverHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 6,
  },
  tickerText: {
    color: COLORS.onSurface,
    fontSize: 15,
    fontWeight: "700",
  },
  monoPrice: {
    color: COLORS.onSurface,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "600",
  },
  deltaBadge: {
    paddingHorizontal: 6,
    paddingVertical: 3,
    borderRadius: 6,
  },
  deltaBadgeText: {
    fontFamily: MONO_FONT,
    fontSize: 11,
    fontWeight: "600",
  },
  gainBadge: {
    backgroundColor: COLORS.gainContainer,
  },
  gainBadgeText: {
    color: COLORS.onGainContainer,
  },
  lossBadge: {
    backgroundColor: COLORS.lossContainer,
  },
  lossBadgeText: {
    color: COLORS.onLossContainer,
  },
  warningBadge: {
    backgroundColor: COLORS.warningContainer,
  },
  warningBadgeText: {
    color: COLORS.onWarningContainer,
  },
  stackGapSm: {
    gap: 8,
  },
  watchlistCard: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceLow,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 12,
  },
  watchlistLeft: {
    flex: 1,
    gap: 4,
  },
  tickerRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  exchangeText: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 11,
  },
  volumeText: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 12,
  },
  watchlistRight: {
    alignItems: "flex-end",
    gap: 4,
  },
  bellButton: {
    width: 36,
    height: 36,
    borderRadius: 9999,
    backgroundColor: COLORS.surfaceHigh,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    alignItems: "center",
    justifyContent: "center",
  },
  bellButtonActive: {
    borderColor: COLORS.primary,
  },
  bellIconText: {
    fontSize: 15,
    opacity: 0.75,
  },
  bellIconActiveText: {
    opacity: 1,
  },
  alertsTitleGroup: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  countBadge: {
    minWidth: 24,
    height: 24,
    paddingHorizontal: 8,
    borderRadius: 9999,
    backgroundColor: COLORS.primaryContainer,
    alignItems: "center",
    justifyContent: "center",
  },
  countBadgeText: {
    color: COLORS.onPrimaryContainer,
    fontFamily: MONO_FONT,
    fontSize: 12,
    fontWeight: "700",
  },
  setAlertButton: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 8,
    backgroundColor: COLORS.primaryContainer,
  },
  setAlertButtonText: {
    color: COLORS.onPrimaryContainer,
    fontSize: 12,
    fontWeight: "700",
  },
  emptyCard: {
    padding: 16,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceCard,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
  },
  alertCard: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceCard,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 12,
  },
  alertInfo: {
    flex: 1,
    gap: 4,
  },
  statusPill: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 9999,
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(4, 11, 8, 0.84)",
    justifyContent: "center",
    alignItems: "center",
    padding: 16,
  },
  modalCard: {
    width: "100%",
    maxWidth: 400,
    borderRadius: 16,
    backgroundColor: COLORS.surfaceHigh,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    padding: 20,
    gap: 16,
  },
  modalHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "flex-start",
    gap: 12,
  },
  modalTitle: {
    color: COLORS.onSurface,
    fontSize: 18,
    fontWeight: "700",
  },
  modalTickerHighlight: {
    color: COLORS.onSurface,
    fontWeight: "700",
  },
  closeButton: {
    width: 32,
    height: 32,
    borderRadius: 9999,
    backgroundColor: COLORS.surfaceCard,
    alignItems: "center",
    justifyContent: "center",
  },
  closeButtonText: {
    color: COLORS.onSurfaceVariant,
    fontSize: 14,
    fontWeight: "700",
  },
  tickerChipsRow: {
    gap: 6,
  },
  tickerChip: {
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 8,
    backgroundColor: COLORS.surfaceLowest,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
  },
  tickerChipActive: {
    backgroundColor: COLORS.primaryContainer,
    borderColor: COLORS.primaryContainer,
  },
  tickerChipText: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 12,
    fontWeight: "600",
  },
  tickerChipTextActive: {
    color: COLORS.onPrimaryContainer,
  },
  segmentedTabs: {
    flexDirection: "row",
    padding: 4,
    borderRadius: 8,
    backgroundColor: COLORS.surfaceLowest,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 4,
  },
  segmentTab: {
    flex: 1,
    paddingVertical: 8,
    borderRadius: 6,
    alignItems: "center",
  },
  segmentTabActive: {
    backgroundColor: COLORS.primaryContainer,
  },
  segmentTabText: {
    color: COLORS.onSurfaceVariant,
    fontSize: 12,
    fontWeight: "600",
  },
  segmentTabTextActive: {
    color: COLORS.onPrimaryContainer,
  },
  inputGroup: {
    gap: 6,
  },
  inputLabel: {
    color: COLORS.onSurfaceVariant,
    fontSize: 12,
    fontWeight: "600",
  },
  input: {
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: 10,
    backgroundColor: COLORS.surfaceLowest,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    color: COLORS.onSurface,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "600",
  },
  modalErrorText: {
    color: COLORS.loss,
    fontSize: 12,
    fontWeight: "600",
  },
  modalActions: {
    flexDirection: "row",
    justifyContent: "flex-end",
    gap: 8,
  },
  cancelButton: {
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: 8,
    backgroundColor: COLORS.surfaceCard,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
  },
  cancelButtonText: {
    color: COLORS.onSurface,
    fontSize: 14,
    fontWeight: "600",
  },
  saveButton: {
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: 8,
    backgroundColor: COLORS.primaryContainer,
  },
  saveButtonText: {
    color: COLORS.onPrimaryContainer,
    fontSize: 14,
    fontWeight: "700",
  },
  newsPredictorCard: {
    padding: 14,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceCard,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 12,
  },
  newsInput: {
    minHeight: 62,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: 10,
    backgroundColor: COLORS.surfaceLowest,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    color: COLORS.onSurface,
    fontSize: 13,
  },
  newsActionRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  newsResultBox: {
    padding: 10,
    borderRadius: 8,
    backgroundColor: COLORS.surfaceLowest,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 4,
  },
  newsResultHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
});
