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
import Svg, { Circle } from "react-native-svg";

export interface SectorAllocation {
  sector: string;
  market_value: number;
  weight_pct: number;
  exceeds_limit: boolean;
}

export interface DividendCalendarItem {
  ticker: string;
  ex_date: string;
  pay_date: string;
  shares: number;
  amount_per_share: number;
  expected_total_payout: number;
}

export interface PortfolioSummaryResponse {
  total_portfolio_value: number;
  concentration_warning: boolean;
  concentration_threshold_pct: number;
  concentration_message: string | null;
  sectors: SectorAllocation[];
  dividend_calendar: DividendCalendarItem[];
  total_expected_dividends: number;
}

export interface PortfolioMfeProps {
  bffUrl: string;
}

const MONO_FONT = Platform.select({
  ios: "Menlo",
  android: "monospace",
  default: "monospace",
});

const COLORS = {
  surface: "#06110C",
  surfaceLow: "#0B1A13",
  surfaceCard: "#10221A",
  surfaceHigh: "#162B22",
  outlineVariant: "#243D32",
  onSurface: "#E2EFE9",
  onSurfaceVariant: "#B6CEC3",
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

const SECTOR_PALETTE = ["#60A5FA", "#34D399", "#FBBF24", "#B4C5FF", "#FB7185"];

function formatCurrency(value: number): string {
  return `$${value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatShortDate(isoDate: string): string {
  const parsed = new Date(`${isoDate}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) {
    return isoDate;
  }
  return parsed.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

export function PortfolioMfe({ bffUrl }: PortfolioMfeProps): React.ReactElement {
  const [summary, setSummary] = useState<PortfolioSummaryResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const fetchSummary = useCallback(async () => {
    try {
      const response = await fetch(`${bffUrl}/api/v1/portfolio/summary`);
      if (!response.ok) {
        throw new Error(`Portfolio request failed (${response.status})`);
      }
      const data = (await response.json()) as PortfolioSummaryResponse;
      setSummary(data);
      setError(null);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to load portfolio";
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [bffUrl]);

  useEffect(() => {
    void fetchSummary();
  }, [fetchSummary]);

  if (loading && !summary) {
    return (
      <View style={styles.centerBox}>
        <ActivityIndicator size="large" color={COLORS.gain} />
        <Text style={styles.mutedText}>Loading portfolio &amp; dividends...</Text>
      </View>
    );
  }

  if (!summary) {
    return (
      <View style={styles.centerBox}>
        <Text style={styles.errorText}>{error ?? "Portfolio unavailable"}</Text>
        <TouchableOpacity
          style={styles.retryButton}
          onPress={() => void fetchSummary()}
        >
          <Text style={styles.retryButtonText}>Retry</Text>
        </TouchableOpacity>
      </View>
    );
  }

  const portfolioYieldPct =
    summary.total_portfolio_value > 0
      ? (summary.total_expected_dividends / summary.total_portfolio_value) * 100
      : 0;

  const radius = 52;
  const circumference = 2 * Math.PI * radius;
  let runningOffset = 0;
  const donutSegments = summary.sectors.map((sector, index) => {
    const dashLength = (sector.weight_pct / 100) * circumference;
    const segment = {
      sector: sector.sector,
      color: SECTOR_PALETTE[index % SECTOR_PALETTE.length],
      dashArray: `${dashLength.toFixed(2)} ${circumference.toFixed(2)}`,
      dashOffset: -runningOffset,
    };
    runningOffset += dashLength;
    return segment;
  });

  const leadSector = summary.sectors[0];

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.contentContainer}
      showsVerticalScrollIndicator={false}
    >
      {error ? (
        <View style={styles.errorBanner}>
          <Text style={styles.errorText}>{error}</Text>
          <TouchableOpacity onPress={() => void fetchSummary()}>
            <Text style={styles.retryLink}>Refresh</Text>
          </TouchableOpacity>
        </View>
      ) : null}

      {/* Total Portfolio Value Summary */}
      <View style={styles.summaryCard}>
        <View style={styles.summaryTopRow}>
          <Text style={styles.summaryLabel}>TOTAL PORTFOLIO VALUE</Text>
          <View style={styles.gainPill}>
            <Text style={styles.gainPillText}>Holdings Basis</Text>
          </View>
        </View>

        <Text style={styles.displayValue}>
          {formatCurrency(summary.total_portfolio_value)}
        </Text>

        <View style={styles.summaryStatsRow}>
          <View style={styles.statColumn}>
            <Text style={styles.mutedText}>Expected Dividends</Text>
            <Text style={styles.statValue}>
              {formatCurrency(summary.total_expected_dividends)}
            </Text>
          </View>
          <View style={styles.statColumn}>
            <Text style={styles.mutedText}>Dividend Yield</Text>
            <Text style={styles.statGainValue}>{portfolioYieldPct.toFixed(2)}%</Text>
          </View>
        </View>
      </View>

      {/* Sector Allocation Donut & Concentration Warning */}
      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <Text style={styles.sectionTitle}>Sector Allocation</Text>
          <Text style={styles.monoMuted}>{summary.sectors.length} Sectors</Text>
        </View>

        <View style={styles.allocationCard}>
          <View style={styles.donutRow}>
            <View style={styles.donutWrapper}>
              <Svg width={128} height={128} viewBox="0 0 140 140">
                <Circle
                  cx={70}
                  cy={70}
                  r={radius}
                  fill="none"
                  stroke={COLORS.surfaceHigh}
                  strokeWidth={18}
                />
                {donutSegments.map((seg) => (
                  <Circle
                    key={seg.sector}
                    cx={70}
                    cy={70}
                    r={radius}
                    fill="none"
                    stroke={seg.color}
                    strokeWidth={18}
                    strokeDasharray={seg.dashArray}
                    strokeDashoffset={seg.dashOffset}
                    rotation={-90}
                    origin="70, 70"
                  />
                ))}
              </Svg>
              <View style={styles.donutCenter} pointerEvents="none">
                <Text style={styles.donutCenterPct}>
                  {leadSector ? `${leadSector.weight_pct.toFixed(0)}%` : "0%"}
                </Text>
                <Text style={styles.donutCenterLabel} numberOfLines={1}>
                  {leadSector?.sector ?? "N/A"}
                </Text>
              </View>
            </View>

            <View style={styles.legendList}>
              {summary.sectors.map((sector, index) => {
                const color = SECTOR_PALETTE[index % SECTOR_PALETTE.length];
                return (
                  <View key={sector.sector} style={styles.legendItem}>
                    <View style={styles.legendLabelRow}>
                      <View style={styles.legendLeft}>
                        <View
                          style={[styles.legendDot, { backgroundColor: color }]}
                        />
                        <Text style={styles.legendName}>{sector.sector}</Text>
                      </View>
                      <Text style={styles.legendPct}>
                        {sector.weight_pct.toFixed(1)}%
                      </Text>
                    </View>
                    <View style={styles.progressTrack}>
                      <View
                        style={[
                          styles.progressFill,
                          {
                            width: `${Math.min(100, sector.weight_pct)}%`,
                            backgroundColor: color,
                          },
                        ]}
                      />
                    </View>
                  </View>
                );
              })}
            </View>
          </View>

          {summary.concentration_warning ? (
            <View style={styles.warningBanner}>
              <Text style={styles.warningIcon}>⚠</Text>
              <Text style={styles.warningText}>
                {summary.concentration_message ??
                  `High Sector Concentration: exceeds ${summary.concentration_threshold_pct}%`}
              </Text>
            </View>
          ) : null}
        </View>
      </View>

      {/* Chronological Dividend Calendar */}
      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <Text style={styles.sectionTitle}>Dividend Calendar</Text>
          <Text style={styles.monoMuted}>Chronological</Text>
        </View>

        <View style={styles.stackGapSm}>
          {summary.dividend_calendar.map((item) => (
            <View
              key={`${item.ticker}-${item.ex_date}`}
              style={styles.dividendCard}
            >
              <View style={styles.dividendLeft}>
                <View style={styles.dividendTopRow}>
                  <Text style={styles.tickerText}>{item.ticker}</Text>
                  <View style={styles.datePill}>
                    <Text style={styles.datePillText}>
                      Ex-Div {formatShortDate(item.ex_date)}
                    </Text>
                  </View>
                </View>
                <Text style={styles.monoMuted}>
                  Payout: ${item.amount_per_share.toFixed(2)} / sh · {item.shares} sh
                </Text>
                <Text style={styles.mutedText}>
                  Pay Date: {formatShortDate(item.pay_date)}
                </Text>
              </View>

              <View style={styles.dividendRight}>
                <Text style={styles.dividendPayout}>
                  {formatCurrency(item.expected_total_payout)}
                </Text>
                <Text style={styles.mutedText}>Expected</Text>
              </View>
            </View>
          ))}
        </View>
      </View>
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
    justifyContent: "space-between",
    alignItems: "center",
  },
  errorText: {
    color: COLORS.onLossContainer,
    fontSize: 13,
  },
  retryLink: {
    color: COLORS.onLossContainer,
    fontWeight: "700",
    fontSize: 12,
  },
  retryButton: {
    paddingHorizontal: 16,
    paddingVertical: 8,
    borderRadius: 8,
    backgroundColor: COLORS.surfaceHigh,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
  },
  retryButtonText: {
    color: COLORS.onSurface,
    fontWeight: "600",
  },
  summaryCard: {
    padding: 16,
    borderRadius: 16,
    backgroundColor: COLORS.surfaceCard,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 12,
  },
  summaryTopRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  summaryLabel: {
    color: COLORS.onSurfaceVariant,
    fontSize: 11,
    fontWeight: "700",
    letterSpacing: 0.8,
  },
  gainPill: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 6,
    backgroundColor: COLORS.gainContainer,
  },
  gainPillText: {
    color: COLORS.onGainContainer,
    fontFamily: MONO_FONT,
    fontSize: 11,
    fontWeight: "600",
  },
  displayValue: {
    color: COLORS.onSurface,
    fontFamily: MONO_FONT,
    fontSize: 28,
    fontWeight: "700",
  },
  summaryStatsRow: {
    flexDirection: "row",
    paddingTop: 12,
    borderTopWidth: 1,
    borderTopColor: COLORS.outlineVariant,
    gap: 16,
  },
  statColumn: {
    flex: 1,
    gap: 4,
  },
  statValue: {
    color: COLORS.onSurface,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "600",
  },
  statGainValue: {
    color: COLORS.gain,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "600",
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
  mutedText: {
    color: COLORS.onSurfaceVariant,
    fontSize: 12,
  },
  monoMuted: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 12,
  },
  allocationCard: {
    padding: 16,
    borderRadius: 16,
    backgroundColor: COLORS.surfaceLow,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    gap: 16,
  },
  donutRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 16,
  },
  donutWrapper: {
    width: 128,
    height: 128,
    alignItems: "center",
    justifyContent: "center",
  },
  donutCenter: {
    position: "absolute",
    alignItems: "center",
    justifyContent: "center",
    width: 72,
  },
  donutCenterPct: {
    color: COLORS.onSurface,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "700",
  },
  donutCenterLabel: {
    color: COLORS.onSurfaceVariant,
    fontSize: 11,
  },
  legendList: {
    flex: 1,
    gap: 12,
  },
  legendItem: {
    gap: 4,
  },
  legendLabelRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  legendLeft: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  legendDot: {
    width: 10,
    height: 10,
    borderRadius: 3,
  },
  legendName: {
    color: COLORS.onSurface,
    fontSize: 13,
    fontWeight: "500",
  },
  legendPct: {
    color: COLORS.onSurface,
    fontFamily: MONO_FONT,
    fontSize: 13,
    fontWeight: "600",
  },
  progressTrack: {
    height: 5,
    borderRadius: 9999,
    backgroundColor: COLORS.surfaceHigh,
    overflow: "hidden",
  },
  progressFill: {
    height: "100%",
    borderRadius: 9999,
  },
  warningBanner: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.warningContainer,
    borderWidth: 1,
    borderColor: COLORS.warning,
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  warningIcon: {
    color: COLORS.warning,
    fontSize: 16,
  },
  warningText: {
    color: COLORS.onWarningContainer,
    fontSize: 13,
    fontWeight: "600",
    flex: 1,
  },
  stackGapSm: {
    gap: 8,
  },
  dividendCard: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: COLORS.surfaceLow,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 12,
  },
  dividendLeft: {
    flex: 1,
    gap: 4,
  },
  dividendTopRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  tickerText: {
    color: COLORS.onSurface,
    fontSize: 15,
    fontWeight: "700",
  },
  datePill: {
    paddingHorizontal: 6,
    paddingVertical: 3,
    borderRadius: 6,
    backgroundColor: COLORS.surfaceHigh,
  },
  datePillText: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 11,
    fontWeight: "600",
  },
  dividendRight: {
    alignItems: "flex-end",
    gap: 4,
  },
  dividendPayout: {
    color: COLORS.gain,
    fontFamily: MONO_FONT,
    fontSize: 16,
    fontWeight: "700",
  },
});
