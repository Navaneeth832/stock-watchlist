import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from "react-native";

export interface EarningsSnapshot {
  ticker: string;
  quarter: string;
  revenue: number;
  prev_revenue: number;
  revenue_delta_pct: number;
  net_profit: number;
  prev_net_profit: number;
  net_profit_delta_pct: number;
  margin_pct: number;
  prev_margin_pct: number;
  margin_delta_pct: number;
  highlights: string[];
}

export interface MarketNewsItem {
  ticker: string;
  headline: string;
  sentiment: "positive" | "neutral" | "negative";
  published_at: string;
  dip_risk_score?: number | null;
  analysis_reason?: string | null;
  analyzer_source?: "groq" | "fallback" | null;
}

export interface EarningsDetailResponse {
  snapshot: EarningsSnapshot;
  news: MarketNewsItem[];
}

export interface EarningsMfeProps {
  bffUrl: string;
}

const TICKERS = [
  "NVDA",
  "AAPL",
  "RELIANCE",
  "TCS",
  "MSFT",
  "GOOGL",
  "AMZN",
  "INFY",
  "HDFCBANK",
  "JPM",
];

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
  primaryContainer: "#2563EB",
  onPrimaryContainer: "#EEEFFF",
  gainContainer: "#064E3B",
  onGainContainer: "#A7F3D0",
  loss: "#FB7185",
  lossContainer: "#4C0519",
  onLossContainer: "#FECDD3",
  warningContainer: "#451A03",
  onWarningContainer: "#FDE68A",
};

function formatBillions(value: number): string {
  return `$${value.toFixed(2)}B`;
}

function formatDelta(value: number, suffix = "YoY"): string {
  const sign = value >= 0 ? "+" : "";
  return `${sign}${value.toFixed(1)}% ${suffix}`;
}

function formatNewsTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getSentimentMeta(sentiment: MarketNewsItem["sentiment"]): {
  label: string;
  bg: string;
  text: string;
} {
  if (sentiment === "positive") {
    return {
      label: "Bullish",
      bg: COLORS.gainContainer,
      text: COLORS.onGainContainer,
    };
  }
  if (sentiment === "negative") {
    return {
      label: "Bearish",
      bg: COLORS.lossContainer,
      text: COLORS.onLossContainer,
    };
  }
  return {
    label: "Neutral",
    bg: COLORS.warningContainer,
    text: COLORS.onWarningContainer,
  };
}

export function EarningsMfe({ bffUrl }: EarningsMfeProps): React.ReactElement {
  const [selectedTicker, setSelectedTicker] = useState<string>("NVDA");
  const [data, setData] = useState<EarningsDetailResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const fetchEarnings = useCallback(
    async (ticker: string) => {
      setLoading(true);
      try {
        const response = await fetch(`${bffUrl}/api/v1/earnings/${ticker}`);
        if (!response.ok) {
          throw new Error(`Earnings request failed (${response.status})`);
        }
        const payload = (await response.json()) as EarningsDetailResponse;
        setData(payload);
        setError(null);
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Failed to load earnings";
        setError(message);
      } finally {
        setLoading(false);
      }
    },
    [bffUrl],
  );

  useEffect(() => {
    void fetchEarnings(selectedTicker);
  }, [selectedTicker, fetchEarnings]);

  const snapshot = data?.snapshot;

  const kpiCards = snapshot
    ? [
        {
          label: "Revenue",
          delta: snapshot.revenue_delta_pct,
          current: formatBillions(snapshot.revenue),
          previous: formatBillions(snapshot.prev_revenue),
        },
        {
          label: "Net Profit",
          delta: snapshot.net_profit_delta_pct,
          current: formatBillions(snapshot.net_profit),
          previous: formatBillions(snapshot.prev_net_profit),
        },
        {
          label: "Operating Margin",
          delta: snapshot.margin_delta_pct,
          current: `${snapshot.margin_pct.toFixed(1)}%`,
          previous: `${snapshot.prev_margin_pct.toFixed(1)}%`,
        },
      ]
    : [];

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.contentContainer}
      showsVerticalScrollIndicator={false}
    >
      {/* Ticker Selector Bar */}
      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <Text style={styles.sectionTitle}>Earnings Snapshots</Text>
          <Text style={styles.monoMuted}>
            {snapshot ? snapshot.quarter : "Quarterly"}
          </Text>
        </View>

        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={styles.tickerSelectorTrack}
        >
          {TICKERS.map((ticker) => {
            const active = ticker === selectedTicker;
            return (
              <TouchableOpacity
                key={ticker}
                style={[styles.tickerTab, active && styles.tickerTabActive]}
                onPress={() => setSelectedTicker(ticker)}
              >
                <Text
                  style={[
                    styles.tickerTabText,
                    active && styles.tickerTabTextActive,
                  ]}
                >
                  {ticker}
                </Text>
              </TouchableOpacity>
            );
          })}
        </ScrollView>
      </View>

      {error ? (
        <View style={styles.errorBanner}>
          <Text style={styles.errorText}>{error}</Text>
          <TouchableOpacity onPress={() => void fetchEarnings(selectedTicker)}>
            <Text style={styles.retryLink}>Retry</Text>
          </TouchableOpacity>
        </View>
      ) : null}

      {loading && !snapshot ? (
        <View style={styles.centerBox}>
          <ActivityIndicator size="large" color="#34D399" />
          <Text style={styles.mutedText}>
            Loading {selectedTicker} quarterly results...
          </Text>
        </View>
      ) : snapshot ? (
        <>
          {/* Quarterly Performance KPI Cards */}
          <View style={styles.section}>
            <View style={styles.sectionHeader}>
              <Text style={styles.subTitle}>Quarterly Performance</Text>
              <Text style={styles.mutedText}>Current vs Previous</Text>
            </View>

            <View style={styles.stackGapSm}>
              {kpiCards.map((kpi) => {
                const positive = kpi.delta >= 0;
                return (
                  <View key={kpi.label} style={styles.kpiCard}>
                    <View style={styles.kpiHeader}>
                      <Text style={styles.kpiLabel}>{kpi.label}</Text>
                      <View
                        style={[
                          styles.deltaPill,
                          positive ? styles.gainBadge : styles.lossBadge,
                        ]}
                      >
                        <Text
                          style={[
                            styles.deltaPillText,
                            positive
                              ? styles.gainBadgeText
                              : styles.lossBadgeText,
                          ]}
                        >
                          {formatDelta(kpi.delta)}
                        </Text>
                      </View>
                    </View>

                    <View style={styles.kpiColumns}>
                      <View style={styles.kpiCol}>
                        <Text style={styles.mutedText}>Current Quarter</Text>
                        <Text style={styles.kpiCurrentValue}>{kpi.current}</Text>
                      </View>
                      <View style={styles.kpiColBordered}>
                        <Text style={styles.mutedText}>Previous Quarter</Text>
                        <Text style={styles.kpiPrevValue}>{kpi.previous}</Text>
                      </View>
                    </View>
                  </View>
                );
              })}
            </View>

            {snapshot.highlights.length > 0 ? (
              <View style={styles.highlightsCard}>
                <Text style={styles.highlightsTitle}>Quarter Highlights</Text>
                {snapshot.highlights.map((bullet) => (
                  <Text key={bullet} style={styles.highlightBullet}>
                    • {bullet}
                  </Text>
                ))}
              </View>
            ) : null}
          </View>

          {/* Market News Feed */}
          <View style={styles.section}>
            <View style={styles.sectionHeader}>
              <Text style={styles.sectionTitle}>Market News</Text>
              <Text style={styles.monoMuted}>Live Sentiment</Text>
            </View>

            <View style={styles.stackGapSm}>
              {(data?.news ?? []).map((item, idx) => {
                const sentimentMeta = getSentimentMeta(item.sentiment);
                return (
                  <View
                    key={`${item.ticker}-${idx}-${item.headline}`}
                    style={styles.newsCard}
                  >
                    <View style={styles.newsHeader}>
                      <Text style={styles.monoMuted}>
                        {item.ticker} · {formatNewsTime(item.published_at)}
                      </Text>
                      <View
                        style={[
                          styles.sentimentPill,
                          { backgroundColor: sentimentMeta.bg },
                        ]}
                      >
                        <Text
                          style={[
                            styles.sentimentText,
                            { color: sentimentMeta.text },
                          ]}
                        >
                          {sentimentMeta.label}
                        </Text>
                      </View>
                    </View>
                    <Text style={styles.newsHeadline}>{item.headline}</Text>
                    {item.dip_risk_score !== undefined && item.dip_risk_score !== null ? (
                      <Text style={styles.monoMuted}>
                        Dip Risk {(item.dip_risk_score * 100).toFixed(0)}% ·{" "}
                        {item.analyzer_source === "groq" ? "Groq gpt-oss-120b" : "Risk Model"}
                        {item.analysis_reason ? ` — ${item.analysis_reason}` : ""}
                      </Text>
                    ) : null}
                  </View>
                );
              })}
            </View>
          </View>
        </>
      ) : null}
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
    alignItems: "center",
    justifyContent: "center",
    paddingVertical: 40,
    gap: 12,
  },
  section: {
    gap: 12,
  },
  sectionHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  sectionTitle: {
    color: COLORS.onSurface,
    fontSize: 18,
    fontWeight: "700",
  },
  subTitle: {
    color: COLORS.onSurface,
    fontSize: 15,
    fontWeight: "700",
  },
  mutedText: {
    color: COLORS.onSurfaceVariant,
    fontSize: 12,
  },
  monoMuted: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 12,
  },
  tickerSelectorTrack: {
    padding: 4,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceLowest,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 4,
  },
  tickerTab: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 8,
  },
  tickerTabActive: {
    backgroundColor: COLORS.primaryContainer,
  },
  tickerTabText: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 12,
    fontWeight: "600",
  },
  tickerTabTextActive: {
    color: COLORS.onPrimaryContainer,
  },
  errorBanner: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.lossContainer,
    borderWidth: 1,
    borderColor: COLORS.loss,
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  errorText: {
    color: COLORS.onLossContainer,
    fontSize: 12,
    flex: 1,
  },
  retryLink: {
    color: COLORS.onLossContainer,
    fontWeight: "700",
    fontSize: 12,
  },
  stackGapSm: {
    gap: 8,
  },
  kpiCard: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceCard,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 10,
  },
  kpiHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  kpiLabel: {
    color: COLORS.onSurface,
    fontSize: 14,
    fontWeight: "600",
  },
  deltaPill: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 6,
  },
  deltaPillText: {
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
  kpiColumns: {
    flexDirection: "row",
    paddingTop: 8,
    borderTopWidth: 1,
    borderTopColor: COLORS.outlineVariant,
    gap: 12,
  },
  kpiCol: {
    flex: 1,
    gap: 4,
  },
  kpiColBordered: {
    flex: 1,
    gap: 4,
    paddingLeft: 12,
    borderLeftWidth: 1,
    borderLeftColor: COLORS.outlineVariant,
  },
  kpiCurrentValue: {
    color: COLORS.onSurface,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "700",
  },
  kpiPrevValue: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "600",
  },
  highlightsCard: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceLow,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 6,
  },
  highlightsTitle: {
    color: COLORS.onSurface,
    fontSize: 13,
    fontWeight: "700",
  },
  highlightBullet: {
    color: COLORS.onSurfaceVariant,
    fontSize: 12,
    lineHeight: 18,
  },
  newsCard: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceLow,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 8,
  },
  newsHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 8,
  },
  sentimentPill: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 6,
  },
  sentimentText: {
    fontSize: 11,
    fontWeight: "700",
  },
  newsHeadline: {
    color: COLORS.onSurface,
    fontSize: 14,
    fontWeight: "600",
    lineHeight: 20,
  },
});
