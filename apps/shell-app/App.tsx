import React, { useEffect, useRef, useState } from "react";
import { MaterialIcons } from "@expo/vector-icons";
import { StatusBar } from "expo-status-bar";
import {
  Platform,
  SafeAreaView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from "react-native";
import Svg, { Circle, Path, Rect } from "react-native-svg";
import { EarningsMfe } from "@stock-pulse/mfe-earnings";
import { PortfolioMfe } from "@stock-pulse/mfe-portfolio";
import { CacheStatusInfo, WatchlistMfe } from "@stock-pulse/mfe-watchlist";

type TabKey = "watchlist" | "portfolio" | "earnings";
type WsConnectionState = "connecting" | "live" | "reconnecting";

interface PushAlertEvent {
  type: string;
  alert_id?: number;
  ticker?: string;
  condition_type?: string;
  target_value?: number;
  actual_value?: number;
  message?: string;
  triggered_at?: string;
}

const BFF_URL =
  process.env.EXPO_PUBLIC_BFF_URL?.replace(/\/$/, "") ?? "http://localhost:8000";
const WS_URL =
  process.env.EXPO_PUBLIC_WS_URL?.replace(/\/$/, "") ?? "ws://localhost:8000";

const MONO_FONT = Platform.select({
  ios: "Menlo",
  android: "monospace",
  default: "monospace",
});

const COLORS = {
  surface: "#06110C",
  surfaceLowest: "#040B08",
  surfaceLow: "#0B1A13",
  surfaceHigh: "#162B22",
  outlineVariant: "#243D32",
  onSurface: "#E2EFE9",
  onSurfaceVariant: "#B6CEC3",
  primary: "#B4C5FF",
  gain: "#34D399",
  gainContainer: "#064E3B",
  onGainContainer: "#A7F3D0",
  loss: "#FB7185",
  onLoss: "#4C0519",
  lossContainer: "#4C0519",
  onLossContainer: "#FECDD3",
  warning: "#FBBF24",
  warningContainer: "#451A03",
  onWarningContainer: "#FDE68A",
};

export default function App(): React.ReactElement {
  const [activeTab, setActiveTab] = useState<TabKey>("watchlist");
  const [wsState, setWsState] = useState<WsConnectionState>("connecting");
  const [cacheStatus, setCacheStatus] = useState<CacheStatusInfo | null>(null);
  const [toastAlert, setToastAlert] = useState<PushAlertEvent | null>(null);
  const [alertRefreshKey, setAlertRefreshKey] = useState<number>(0);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let cancelled = false;
    let socket: WebSocket | null = null;

    const connectWebSocket = () => {
      if (cancelled) {
        return;
      }
      setWsState((prev) => (prev === "live" ? "live" : "connecting"));
      socket = new WebSocket(`${WS_URL}/ws/alerts`);

      socket.onopen = () => {
        if (!cancelled) {
          setWsState("live");
        }
      };

      socket.onmessage = (event) => {
        if (cancelled) {
          return;
        }
        try {
          const payload = JSON.parse(String(event.data)) as PushAlertEvent;
          if (payload.type === "connection_ack") {
            setWsState("live");
            return;
          }
          if (payload.type === "alert.triggered" || payload.alert_id !== undefined) {
            setToastAlert(payload);
            setAlertRefreshKey((prev) => prev + 1);
          }
        } catch {
          // Ignore non-JSON frames on the alert stream.
        }
      };

      socket.onerror = () => {
        if (!cancelled) {
          setWsState("reconnecting");
        }
      };

      socket.onclose = () => {
        if (!cancelled) {
          setWsState("reconnecting");
          reconnectTimerRef.current = setTimeout(connectWebSocket, 3000);
        }
      };
    };

    connectWebSocket();

    return () => {
      cancelled = true;
      if (reconnectTimerRef.current) {
        clearTimeout(reconnectTimerRef.current);
      }
      if (socket && socket.readyState <= WebSocket.OPEN) {
        socket.close();
      }
    };
  }, []);

  const isWsLive = wsState === "live";

  return (
    <SafeAreaView style={styles.root}>
      <StatusBar style="light" />

      <View style={styles.shellFrame}>
        {/* Floating Push-Alert Toast Banner */}
        {toastAlert ? (
          <View style={styles.toastWrapper}>
            <View style={styles.toastBanner}>
              <View style={styles.toastLeft}>
                <View style={styles.toastIconCircle}>
                  <MaterialIcons
                    name="notifications-active"
                    size={16}
                    color={COLORS.onLoss}
                  />
                </View>
                <Text style={styles.toastText}>
                  <Text style={styles.toastPrefix}>
                    {toastAlert.condition_type === "NEWS_DIP_RISK"
                      ? "AI DIP ALERT: "
                      : "PRICE ALERT: "}
                  </Text>
                  {toastAlert.message ??
                    `${toastAlert.ticker ?? "Stock"} triggered ${toastAlert.condition_type ?? "alert"}`}
                </Text>
              </View>
              <TouchableOpacity
                style={styles.toastClose}
                onPress={() => setToastAlert(null)}
                accessibilityLabel="Dismiss price alert"
              >
                <MaterialIcons
                  name="close"
                  size={16}
                  color={COLORS.onLossContainer}
                />
              </TouchableOpacity>
            </View>
          </View>
        ) : null}

        {/* Top Header (Shell Parity) */}
        <View style={styles.header}>
          <View style={styles.headerTopRow}>
            <View style={styles.brandRow}>
              <View style={styles.logoBox}>
                <Svg width={24} height={24} viewBox="0 0 24 24" fill="none">
                  <Rect
                    x={2}
                    y={2}
                    width={20}
                    height={20}
                    rx={5}
                    fill={COLORS.gainContainer}
                    stroke={COLORS.gain}
                    strokeWidth={1.2}
                  />
                  <Path
                    d="M5.5 13.5H8.5L10.5 8.5L13.5 16L15.5 11.5H18.5"
                    stroke={COLORS.gain}
                    strokeWidth={2}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  <Circle cx={18.5} cy={11.5} r={1.5} fill={COLORS.onGainContainer} />
                </Svg>
              </View>
              <Text style={styles.brandTitle}>
                Stock<Text style={styles.brandAccent}>Pulse</Text>
              </Text>
            </View>

            <View
              style={[
                styles.wsBadge,
                isWsLive ? styles.wsBadgeLive : styles.wsBadgeWarn,
              ]}
            >
              <View
                style={[
                  styles.wsDot,
                  { backgroundColor: isWsLive ? COLORS.gain : COLORS.warning },
                ]}
              />
              <Text
                style={[
                  styles.wsBadgeText,
                  isWsLive ? styles.wsTextLive : styles.wsTextWarn,
                ]}
              >
                {isWsLive
                  ? "WS Live"
                  : wsState === "connecting"
                    ? "WS Connecting"
                    : "WS Reconnecting"}
              </Text>
            </View>
          </View>

          <View style={styles.headerSubRow}>
            <View style={styles.redisBadge}>
              <MaterialIcons name="bolt" size={14} color={COLORS.primary} />
              <Text style={styles.redisBadgeText}>
                {cacheStatus
                  ? `Redis Cache ${cacheStatus.status === "HIT" ? "Hit" : "Miss"}: ${cacheStatus.latencyMs}ms`
                  : "Redis Cache: Ready"}
              </Text>
            </View>
            <Text style={styles.marketTag}>US &amp; NSE</Text>
          </View>
        </View>

        {/* Active MFE Content */}
        <View style={styles.contentArea}>
          {activeTab === "watchlist" ? (
            <WatchlistMfe
              bffUrl={BFF_URL}
              refreshTrigger={alertRefreshKey}
              onCacheStatusChange={setCacheStatus}
            />
          ) : activeTab === "portfolio" ? (
            <PortfolioMfe bffUrl={BFF_URL} />
          ) : (
            <EarningsMfe bffUrl={BFF_URL} />
          )}
        </View>

        {/* Bottom Navigation Tab Bar */}
        <View style={styles.tabBar}>
          {(
            [
              {
                key: "watchlist",
                label: "Watchlist",
                icon: "candlestick-chart",
              },
              {
                key: "portfolio",
                label: "Portfolio & Dividends",
                icon: "pie-chart",
              },
              {
                key: "earnings",
                label: "Earnings",
                icon: "event-note",
              },
            ] as const
          ).map((tab) => {
            const selected = activeTab === tab.key;
            const tint = selected ? COLORS.primary : COLORS.onSurfaceVariant;
            return (
              <TouchableOpacity
                key={tab.key}
                style={styles.tabItem}
                onPress={() => setActiveTab(tab.key)}
                accessibilityRole="tab"
                accessibilityState={{ selected }}
              >
                <MaterialIcons name={tab.icon} size={22} color={tint} />
                <Text
                  style={[styles.tabLabel, { color: tint }]}
                  numberOfLines={1}
                >
                  {tab.label}
                </Text>
              </TouchableOpacity>
            );
          })}
        </View>
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    backgroundColor: COLORS.surface,
  },
  shellFrame: {
    flex: 1,
    width: "100%",
    maxWidth: 480,
    alignSelf: "center",
    backgroundColor: COLORS.surface,
  },
  toastWrapper: {
    paddingHorizontal: 16,
    paddingTop: 12,
    paddingBottom: 4,
    backgroundColor: COLORS.surfaceLowest,
  },
  toastBanner: {
    padding: 12,
    borderRadius: 16,
    backgroundColor: COLORS.lossContainer,
    borderWidth: 1,
    borderColor: COLORS.loss,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  toastLeft: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  toastIconCircle: {
    width: 30,
    height: 30,
    borderRadius: 9999,
    backgroundColor: COLORS.loss,
    alignItems: "center",
    justifyContent: "center",
  },
  toastText: {
    flex: 1,
    color: COLORS.onLossContainer,
    fontFamily: MONO_FONT,
    fontSize: 12,
    lineHeight: 16,
  },
  toastPrefix: {
    fontWeight: "700",
  },
  toastClose: {
    width: 28,
    height: 28,
    borderRadius: 9999,
    backgroundColor: "rgba(4, 11, 8, 0.35)",
    alignItems: "center",
    justifyContent: "center",
  },
  header: {
    backgroundColor: COLORS.surfaceLowest,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.outlineVariant,
    paddingHorizontal: 16,
    paddingVertical: 12,
    gap: 8,
  },
  headerTopRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  brandRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  logoBox: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: COLORS.surfaceHigh,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
    alignItems: "center",
    justifyContent: "center",
  },
  brandTitle: {
    color: COLORS.onSurface,
    fontSize: 18,
    fontWeight: "700",
    letterSpacing: -0.2,
  },
  brandAccent: {
    color: COLORS.gain,
  },
  wsBadge: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 9999,
  },
  wsBadgeLive: {
    backgroundColor: COLORS.gainContainer,
  },
  wsBadgeWarn: {
    backgroundColor: COLORS.warningContainer,
  },
  wsDot: {
    width: 8,
    height: 8,
    borderRadius: 9999,
  },
  wsBadgeText: {
    fontFamily: MONO_FONT,
    fontSize: 11,
    fontWeight: "600",
  },
  wsTextLive: {
    color: COLORS.onGainContainer,
  },
  wsTextWarn: {
    color: COLORS.onWarningContainer,
  },
  headerSubRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  redisBadge: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 9999,
    backgroundColor: COLORS.surfaceHigh,
    borderWidth: 1,
    borderColor: COLORS.outlineVariant,
  },
  redisBadgeText: {
    color: COLORS.primary,
    fontFamily: MONO_FONT,
    fontSize: 11,
    fontWeight: "600",
  },
  marketTag: {
    color: COLORS.onSurfaceVariant,
    fontFamily: MONO_FONT,
    fontSize: 11,
  },
  contentArea: {
    flex: 1,
  },
  tabBar: {
    flexDirection: "row",
    backgroundColor: COLORS.surfaceLow,
    borderTopWidth: 1,
    borderTopColor: COLORS.outlineVariant,
    paddingVertical: 8,
    paddingHorizontal: 8,
  },
  tabItem: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 4,
    paddingVertical: 4,
  },
  tabLabel: {
    fontSize: 11,
    fontWeight: "600",
  },
});
