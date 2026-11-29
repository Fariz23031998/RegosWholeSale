import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useEffect, useMemo, useState } from "react";
import clsx from "clsx";
import { DataTable } from "@/components/DataTable/DataTable";
import { CalendarRange, Coins, Download, Search, UserRound, Users, Warehouse } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatAuthError, useAuth } from "@/store/auth";
import { useLanguage } from "@/contexts/LanguageContext";
import { useUserScope } from "@/hooks/use-user-scope";
import { useWarehouseScope } from "@/hooks/use-warehouse-scope";
import {
  buildDashboardCurrencyFilterOptions,
  buildDashboardStockFilterParams,
  collectDashboardCurrencies,
  currencyFilterKey,
  fetchDashboardOutOfStock,
  fetchDashboardOverview,
  formatDashboardPeriodLabel,
  getPeriodLabel,
  parseCurrencyFilterKey,
  presetToCustomRange,
  resolveDashboardPeriodParams,
  resolveDashboardQueryParams,
  serializeDashboardQueryParams,
  type DashboardCustomRange,
  type DashboardCurrencyFilter,
  type DashboardOutOfStockRow,
  type DashboardPeriodPreset,
  type DashboardPaymentRow,
  type DashboardProductRow,
  type DashboardProductTotals,
  type DashboardStats,
  type DashboardTopProduct,
  type TranslateFn,
} from "@/lib/dashboard-api";
import { fetchRegosDefaults, fetchRegosReferenceOptions } from "@/lib/settings-api";
import type { RegosDefaultOption } from "@/types/settings";
import { DashboardPeriodModal } from "@/components/Dashboard/DashboardPeriodModal";
import { DashboardProductsPanel } from "@/components/Dashboard/DashboardProductsPanel";
import {
  DashboardPartnersModal,
  formatPartnerFilterLabel,
} from "@/components/Dashboard/DashboardPartnersModal";
import {
  DashboardUsersModal,
  formatUserFilterLabel,
} from "@/components/Dashboard/DashboardUsersModal";
import {
  DashboardWarehousesModal,
  formatWarehouseFilterLabel,
} from "@/components/Dashboard/DashboardWarehousesModal";
import { formatCurrency, formatDateTime } from "@/lib/format";
import { exportDashboardProductsToExcel } from "@/lib/export-dashboard-products";
import { exportDashboardPaymentsToExcel } from "@/lib/export-dashboard-payments";
import { exportDashboardOutOfStockToExcel } from "@/lib/export-dashboard-out-of-stock";
import { formatAmountWithCurrency } from "@/lib/checkout-payments";
import { currencyLabel } from "@/lib/currency-conversion";
import type { RegosCurrencyOption } from "@/types/settings";
import styles from "./Dashboard.module.css";

const COLORS = ["#4f46e5", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444"];
const TOP_PRODUCT_LABEL_WIDTH = 260;
const TOP_PRODUCT_LABEL_LINE_HEIGHT = 15;
const TOP_PRODUCT_LABEL_MAX_CHARS = 38;

type PresetPeriod = Exclude<DashboardPeriodPreset, "custom">;
type DashboardTab = "totals" | "payments" | "products" | "discountedProducts" | "outOfStock";

const DASHBOARD_TABS: DashboardTab[] = ["totals", "payments", "products", "discountedProducts", "outOfStock"];

function formatPaymentDate(timestamp: number): string {
  if (timestamp <= 0) return "—";
  return formatDateTime(new Date(timestamp * 1000).toISOString());
}

function formatQty(value: number): string {
  if (Number.isInteger(value)) return String(value);
  return value.toFixed(2);
}

function outOfStockMatchesSearch(row: DashboardOutOfStockRow, query: string): boolean {
  if (!query) return true;
  const haystack = [
    row.product_name,
    row.code,
    row.barcode,
    String(row.product_id),
    row.stock_name,
    String(row.stock_id),
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query);
}

function formatOptionalCurrency(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return formatCurrency(value);
}

function AmountWithCurrency({
  amount,
  currency,
  className,
}: {
  amount: number;
  currency?: RegosCurrencyOption | null;
  className?: string;
}) {
  const label = currencyLabel(currency);
  return (
    <span className={clsx(styles.amountWithCurrency, className)}>
      <span className={styles.amountFigure}>{formatCurrency(amount)}</span>
      {label ? <span className={styles.currencyUnit}>{label}</span> : null}
    </span>
  );
}

function DashboardAmount({
  amount,
  currency,
  loading,
  className,
}: {
  amount: number;
  currency?: RegosCurrencyOption | null;
  loading: boolean;
  className?: string;
}) {
  if (loading) {
    return <div className={className}>—</div>;
  }
  return (
    <div className={className}>
      <AmountWithCurrency amount={amount} currency={currency} />
    </div>
  );
}

function DashboardInlineAmount({
  amount,
  currency,
  loading,
  className,
}: {
  amount: number;
  currency?: RegosCurrencyOption | null;
  loading: boolean;
  className?: string;
}) {
  if (loading) {
    return <span className={className}>—</span>;
  }
  return (
    <span className={className}>
      <AmountWithCurrency amount={amount} currency={currency} />
    </span>
  );
}

function formatDashboardAmountText(
  amount: number,
  currency: RegosCurrencyOption | null | undefined,
): string {
  if (currency) {
    return formatAmountWithCurrency(amount, currency);
  }
  return formatCurrency(amount);
}

function wrapProductLabel(text: string, maxChars = TOP_PRODUCT_LABEL_MAX_CHARS): string[] {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return ["—"];

  const lines: string[] = [];
  let current = "";

  for (const word of words) {
    const candidate = current ? `${current} ${word}` : word;
    if (candidate.length <= maxChars) {
      current = candidate;
      continue;
    }
    if (current) lines.push(current);
    current = word.length > maxChars ? `${word.slice(0, maxChars - 1)}…` : word;
  }

  if (current) lines.push(current);
  return lines.slice(0, 4);
}

function paymentMatchesSearch(payment: DashboardPaymentRow, query: string): boolean {
  if (!query) return true;
  const haystack = [
    payment.code,
    String(payment.id),
    payment.payment_type_name,
    payment.partner_name,
    payment.attached_user_name,
    payment.category_name,
    currencyLabel(payment.currency),
  ]
    .map((value) => (value ?? "").trim().toLowerCase())
    .filter(Boolean);
  return haystack.some((value) => value.includes(query));
}

type ProductRevenueYAxisTickProps = {
  x?: number;
  y?: number;
  payload?: { value?: string };
};

function ProductRevenueYAxisTick({ x = 0, y = 0, payload }: ProductRevenueYAxisTickProps) {
  const lines = wrapProductLabel(String(payload?.value ?? ""));
  const anchorX = x - 8;

  return (
    <text x={anchorX} y={y} textAnchor="end" fill="#8a93a6" fontSize={11}>
      {lines.map((line, index) => (
        <tspan
          key={`${line}-${index}`}
          x={anchorX}
          dy={index === 0 ? "0.32em" : TOP_PRODUCT_LABEL_LINE_HEIGHT}
        >
          {line}
        </tspan>
      ))}
    </text>
  );
}

function topProductsChartHeight(products: { name: string }[]): number {
  const count = products.length;
  if (count === 0) return 240;

  const maxLines = Math.max(
    1,
    ...products.map((product) => wrapProductLabel(product.name).length),
  );
  const rowHeight = Math.max(52, maxLines * TOP_PRODUCT_LABEL_LINE_HEIGHT + 18);
  return Math.max(260, count * rowHeight + 16);
}

function formatOptionalExchangeRate(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return Number.isInteger(value) ? String(value) : value.toFixed(4).replace(/\.?0+$/, "");
}

function DashboardPaymentTable({
  payments,
  t,
}: {
  payments: DashboardPaymentRow[];
  t: TranslateFn;
}) {
  const columns = useMemo<ColumnDef<DashboardPaymentRow, any>[]>(
    () => [
      {
        id: "receipt",
        accessorFn: (payment) => payment.code || String(payment.id),
        header: t("dashboard.payments.receipt"),
        cell: ({ row }) => `#${row.original.code || row.original.id}`,
      },
      {
        id: "date",
        accessorFn: (payment) => payment.date,
        header: t("common.date"),
        cell: ({ row }) => formatPaymentDate(row.original.date),
      },
      {
        id: "type",
        accessorFn: (payment) => payment.payment_type_name ?? "",
        header: t("common.type"),
        cell: ({ getValue }) => getValue<string>() || "—",
      },
      {
        id: "partner",
        accessorFn: (payment) => payment.partner_name ?? "",
        header: t("dashboard.payments.partner"),
        cell: ({ getValue }) => getValue<string>() || "—",
      },
      {
        id: "user",
        accessorFn: (payment) => payment.attached_user_name ?? "",
        header: t("dashboard.payments.user"),
        cell: ({ getValue }) => getValue<string>() || "—",
      },
      {
        id: "exchangeRate",
        accessorFn: (payment) => payment.exchange_rate ?? 0,
        header: t("dashboard.payments.exchangeRate"),
        meta: { align: "right", cellClassName: styles.right, headerClassName: styles.right },
        cell: ({ row }) => formatOptionalExchangeRate(row.original.exchange_rate),
      },
      {
        id: "amount",
        accessorFn: (payment) => payment.amount ?? 0,
        header: t("common.amount"),
        meta: { align: "right", cellClassName: styles.right, headerClassName: styles.right },
        cell: ({ row }) => (
          <AmountWithCurrency amount={row.original.amount ?? 0} currency={row.original.currency} />
        ),
      },
    ],
    [t],
  );
  return (
    <div className={styles.paymentTableWrap}>
      <DataTable
        tableKey="dashboard.payments"
        data={payments}
        columns={columns}
        className={styles.paymentTable}
        getRowId={(payment) => String(payment.id)}
      />
    </div>
  );
}

function TopProductsRevenueList({
  products,
  displayCurrency,
}: {
  products: DashboardTopProduct[];
  displayCurrency: RegosCurrencyOption | null | undefined;
}) {
  return (
    <div className={styles.topList}>
      {products.map((item, index) => (
        <div key={item.item_id} className={styles.topItem}>
          <div className={styles.topRank}>{index + 1}</div>
          <div className={styles.topContent}>
            <div className={styles.topName}>{item.name}</div>
            <div className={styles.topVal}>
              <AmountWithCurrency amount={item.revenue} currency={displayCurrency} />
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

function BestSellersSection({
  products,
  loading,
  t,
  showTitle = true,
}: {
  products: DashboardTopProduct[];
  loading: boolean;
  t: TranslateFn;
  showTitle?: boolean;
}) {
  return (
    <>
      {showTitle ? (
        <div className={styles.cardTitle}>{t("dashboard.charts.bestSellers")}</div>
      ) : null}
      <div className={styles.cardSub}>{t("dashboard.charts.unitsSold")}</div>
      <div className={styles.topList}>
        {products.length === 0 && !loading && (
          <div style={{ color: "var(--color-text-muted)", fontSize: 13 }}>
            {t("dashboard.charts.noSales")}
          </div>
        )}
        {products.map((item, index) => (
          <div key={item.item_id} className={styles.topItem}>
            <div className={styles.topRank}>{index + 1}</div>
            <div className={styles.topContent}>
              <div className={styles.topName}>{item.name}</div>
              <div className={styles.topVal}>
                {t("dashboard.charts.sold", undefined, { qty: item.qty })}
              </div>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}

export function DashboardPage() {
  const { t } = useLanguage();
  const token = useAuth((s) => s.accessToken);
  const companyId = useAuth((s) => s.user?.company_id);
  const {
    canChangeWarehouse,
    defaultWarehouse,
    ready: warehouseScopeReady,
    scopedStockFilters,
    warehousesForLabel,
  } = useWarehouseScope();
  const {
    canReadAllUsers,
    defaultAttachedUser,
    ready: userScopeReady,
    scopedUserFilters,
    usersForLabel,
  } = useUserScope();
  const [periodPreset, setPeriodPreset] = useState<DashboardPeriodPreset>("week");
  const [customRange, setCustomRange] = useState<DashboardCustomRange | null>(null);
  const [periodModalOpen, setPeriodModalOpen] = useState(false);
  const [warehouseModalOpen, setWarehouseModalOpen] = useState(false);
  const [partnerModalOpen, setPartnerModalOpen] = useState(false);
  const [userModalOpen, setUserModalOpen] = useState(false);
  const [warehouses, setWarehouses] = useState<RegosDefaultOption[]>([]);
  const [partners, setPartners] = useState<RegosDefaultOption[]>([]);
  const [attachedUsers, setAttachedUsers] = useState<RegosDefaultOption[]>([]);
  const [allStocks, setAllStocks] = useState(true);
  const [selectedStockIds, setSelectedStockIds] = useState<number[]>([]);
  const [allPartners, setAllPartners] = useState(true);
  const [selectedPartnerIds, setSelectedPartnerIds] = useState<number[]>([]);
  const [allUsers, setAllUsers] = useState(true);
  const [selectedUserIds, setSelectedUserIds] = useState<number[]>([]);
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [products, setProducts] = useState<DashboardProductRow[]>([]);
  const [productsTotals, setProductsTotals] = useState<DashboardProductTotals | null>(null);
  const [productsTotal, setProductsTotal] = useState(0);
  const [error, setError] = useState("");
  const [productsError, setProductsError] = useState("");
  const [productsSearch, setProductsSearch] = useState("");
  const [exportingProducts, setExportingProducts] = useState(false);
  const [discountedProducts, setDiscountedProducts] = useState<DashboardProductRow[]>([]);
  const [discountedProductsTotals, setDiscountedProductsTotals] = useState<DashboardProductTotals | null>(null);
  const [discountedProductsTotal, setDiscountedProductsTotal] = useState(0);
  const [discountedProductsError, setDiscountedProductsError] = useState("");
  const [discountedProductsSearch, setDiscountedProductsSearch] = useState("");
  const [exportingDiscountedProducts, setExportingDiscountedProducts] = useState(false);
  const [incomePayments, setIncomePayments] = useState<DashboardPaymentRow[]>([]);
  const [outcomePayments, setOutcomePayments] = useState<DashboardPaymentRow[]>([]);
  const [incomePaymentCategoryName, setIncomePaymentCategoryName] = useState<string | null>(null);
  const [outcomePaymentCategoryName, setOutcomePaymentCategoryName] = useState<string | null>(null);
  const [paymentsError, setPaymentsError] = useState("");
  const [paymentsSearch, setPaymentsSearch] = useState("");
  const [exportingPayments, setExportingPayments] = useState(false);
  const [incomePaymentsTotal, setIncomePaymentsTotal] = useState(0);
  const [outcomePaymentsTotal, setOutcomePaymentsTotal] = useState(0);
  const [outOfStockSearch, setOutOfStockSearch] = useState("");
  const [exportingOutOfStock, setExportingOutOfStock] = useState(false);
  const [outOfStockExportError, setOutOfStockExportError] = useState("");
  const [outOfStockWarehouseModalOpen, setOutOfStockWarehouseModalOpen] = useState(false);
  const [outOfStockAllStocks, setOutOfStockAllStocks] = useState(true);
  const [outOfStockSelectedStockIds, setOutOfStockSelectedStockIds] = useState<number[]>([]);
  const [activeTab, setActiveTab] = useState<DashboardTab>("totals");
  const [isNarrow, setIsNarrow] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(max-width: 900px)").matches,
  );
  const [availableCurrencies, setAvailableCurrencies] = useState<RegosCurrencyOption[]>([]);
  const [currencyFilter, setCurrencyFilter] = useState<DashboardCurrencyFilter | null>(null);
  const [defaultsReady, setDefaultsReady] = useState(false);

  const periodParams = useMemo(
    () => resolveDashboardPeriodParams(periodPreset, customRange),
    [customRange, periodPreset],
  );

  const effectiveStockFilters = useMemo(
    () => scopedStockFilters({ allStocks, stockIds: selectedStockIds }),
    [allStocks, scopedStockFilters, selectedStockIds],
  );

  const effectiveOutOfStockFilters = useMemo(
    () =>
      scopedStockFilters({
        allStocks: outOfStockAllStocks,
        stockIds: outOfStockSelectedStockIds,
      }),
    [outOfStockAllStocks, outOfStockSelectedStockIds, scopedStockFilters],
  );

  const effectiveUserFilters = useMemo(
    () => scopedUserFilters({ allUsers, userIds: selectedUserIds }),
    [allUsers, scopedUserFilters, selectedUserIds],
  );

  const warehouseLabelWarehouses = canChangeWarehouse ? warehouses : warehousesForLabel;
  const warehouseLabelFilters = canChangeWarehouse
    ? { allStocks, stockIds: selectedStockIds }
    : effectiveStockFilters;
  const outOfStockLabelFilters = canChangeWarehouse
    ? { allStocks: outOfStockAllStocks, stockIds: outOfStockSelectedStockIds }
    : effectiveOutOfStockFilters;
  const userLabelUsers = canReadAllUsers ? attachedUsers : usersForLabel;
  const userLabelFilters = canReadAllUsers
    ? { allUsers, userIds: selectedUserIds }
    : effectiveUserFilters;

  const queryParams = useMemo(
    () =>
      resolveDashboardQueryParams(periodParams, {
        ...effectiveStockFilters,
        allPartners,
        partnerIds: selectedPartnerIds,
        allUsers: effectiveUserFilters.allUsers,
        userIds: effectiveUserFilters.userIds,
        currencyFilter,
      }),
    [
      allPartners,
      currencyFilter,
      effectiveStockFilters,
      effectiveUserFilters,
      periodParams,
      allPartners ? undefined : selectedPartnerIds,
    ],
  );

  const dashboardQueryKey = useMemo(
    () => serializeDashboardQueryParams(queryParams),
    [
      allPartners,
      effectiveStockFilters.allStocks,
      effectiveUserFilters.allUsers,
      periodParams.start_date,
      periodParams.end_date,
      allPartners ? "" : selectedPartnerIds.join(","),
      effectiveStockFilters.allStocks ? "" : effectiveStockFilters.stockIds.join(","),
      effectiveUserFilters.allUsers ? "" : effectiveUserFilters.userIds.join(","),
      currencyFilter?.currencyId,
      currencyFilter?.mode,
      warehouseScopeReady,
      userScopeReady,
    ],
  );

  const outOfStockStockFilterParams = useMemo(
    () => buildDashboardStockFilterParams(effectiveOutOfStockFilters),
    [effectiveOutOfStockFilters],
  );

  const outOfStockStockFilterKey = useMemo(
    () =>
      `${effectiveOutOfStockFilters.allStocks}:${effectiveOutOfStockFilters.allStocks ? "" : effectiveOutOfStockFilters.stockIds.join(",")}`,
    [effectiveOutOfStockFilters],
  );

  const currencyFilterOptions = useMemo(
    () => buildDashboardCurrencyFilterOptions(availableCurrencies, t),
    [availableCurrencies, t],
  );

  const periodModalRange = useMemo(() => {
    if (periodPreset === "custom" && customRange) return customRange;
    if (periodPreset !== "custom") return presetToCustomRange(periodPreset);
    return presetToCustomRange("week");
  }, [customRange, periodPreset]);

  useEffect(() => {
    const mediaQuery = window.matchMedia("(max-width: 900px)");
    const update = () => setIsNarrow(mediaQuery.matches);
    update();
    mediaQuery.addEventListener("change", update);
    return () => mediaQuery.removeEventListener("change", update);
  }, []);

  const paymentsSearchQuery = paymentsSearch.trim().toLowerCase();
  const filteredIncomePayments = useMemo(
    () => incomePayments.filter((payment) => paymentMatchesSearch(payment, paymentsSearchQuery)),
    [incomePayments, paymentsSearchQuery],
  );
  const filteredOutcomePayments = useMemo(
    () => outcomePayments.filter((payment) => paymentMatchesSearch(payment, paymentsSearchQuery)),
    [outcomePayments, paymentsSearchQuery],
  );
  const loadedPaymentsCount = incomePayments.length + outcomePayments.length;
  const filteredPaymentsCount = filteredIncomePayments.length + filteredOutcomePayments.length;

  useEffect(() => {
    if (!token) {
      setWarehouses([]);
      setPartners([]);
      setAttachedUsers([]);
      setDefaultsReady(false);
      return;
    }

    let cancelled = false;
    setDefaultsReady(false);
    void Promise.all([
      fetchRegosReferenceOptions(token, {
        cacheScope: companyId != null ? { companyId } : undefined,
      }),
      fetchRegosDefaults(token),
    ])
      .then(([options, defaultsResponse]) => {
        if (cancelled) return;
        setPartners(options.partners);
        if (canChangeWarehouse) {
          setWarehouses(options.warehouses);
          setSelectedStockIds((current) =>
            current.length > 0 ? current : options.warehouses.map((warehouse) => warehouse.id),
          );
          setOutOfStockSelectedStockIds((current) =>
            current.length > 0 ? current : options.warehouses.map((warehouse) => warehouse.id),
          );
        }
        if (canReadAllUsers) {
          setAttachedUsers(options.attached_users);
          setSelectedUserIds((current) =>
            current.length > 0 ? current : options.attached_users.map((user) => user.id),
          );
        }
        setSelectedPartnerIds((current) =>
          current.length > 0 ? current : options.partners.map((partner) => partner.id),
        );
        const currencies = collectDashboardCurrencies(
          options.price_types,
          defaultsResponse.defaults.currency,
        );
        setAvailableCurrencies(currencies);
        setCurrencyFilter((current) => {
          if (current) return current;
          const defaultCurrency = defaultsResponse.defaults.currency;
          if (!defaultCurrency?.id) return null;
          return { currencyId: defaultCurrency.id, mode: "all" };
        });
      })
      .catch(() => {
        if (!cancelled) {
          setWarehouses([]);
          setPartners([]);
          setAttachedUsers([]);
        }
      })
      .finally(() => {
        if (!cancelled) setDefaultsReady(true);
      });

    return () => {
      cancelled = true;
    };
  }, [canChangeWarehouse, canReadAllUsers, companyId, token]);

  useEffect(() => {
    if (!warehouseScopeReady || canChangeWarehouse) return;
    if (defaultWarehouse?.id) {
      setAllStocks(false);
      setSelectedStockIds([defaultWarehouse.id]);
      setOutOfStockAllStocks(false);
      setOutOfStockSelectedStockIds([defaultWarehouse.id]);
    }
  }, [canChangeWarehouse, defaultWarehouse, warehouseScopeReady]);

  useEffect(() => {
    if (!userScopeReady || canReadAllUsers) return;
    if (defaultAttachedUser?.id) {
      setAllUsers(false);
      setSelectedUserIds([defaultAttachedUser.id]);
    } else {
      setAllUsers(false);
      setSelectedUserIds([]);
    }
  }, [canReadAllUsers, defaultAttachedUser, userScopeReady]);

  const filtersReady = defaultsReady && warehouseScopeReady && userScopeReady;

  const dashboardDataQuery = useQuery({
    queryKey: ["dashboard", "initial", token, dashboardQueryKey],
    queryFn: async () => fetchDashboardOverview(token!, queryParams),
    enabled: Boolean(token) && filtersReady,
    staleTime: 30_000,
  });

  const outOfStockQuery = useQuery({
    queryKey: ["dashboard", "out-of-stock", token, outOfStockStockFilterKey],
    queryFn: async () => fetchDashboardOutOfStock(token!, outOfStockStockFilterParams),
    enabled: Boolean(token) && filtersReady && activeTab === "outOfStock",
    staleTime: 30_000,
  });

  const outOfStockProducts = outOfStockQuery.data?.products ?? [];
  const outOfStockSearchQuery = outOfStockSearch.trim().toLowerCase();
  const filteredOutOfStockProducts = useMemo(
    () => outOfStockProducts.filter((row) => outOfStockMatchesSearch(row, outOfStockSearchQuery)),
    [outOfStockProducts, outOfStockSearchQuery],
  );
  const outOfStockColumns = useMemo<ColumnDef<DashboardOutOfStockRow, any>[]>(
    () => [
      {
        id: "product",
        accessorFn: (row) => row.product_name,
        header: t("dashboard.outOfStock.columns.product"),
        size: 220,
        meta: { cellClassName: styles.nameCell },
      },
      {
        id: "code",
        accessorFn: (row) => row.code,
        header: t("dashboard.outOfStock.columns.code"),
        cell: ({ getValue }) => getValue<string>() || "—",
      },
      {
        id: "barcode",
        accessorFn: (row) => row.barcode,
        header: t("dashboard.outOfStock.columns.barcode"),
        cell: ({ getValue }) => getValue<string>() || "—",
      },
      {
        id: "warehouse",
        accessorFn: (row) => row.stock_name,
        header: t("dashboard.outOfStock.columns.warehouse"),
      },
      {
        id: "quantity",
        accessorFn: (row) => row.quantity,
        header: t("dashboard.outOfStock.columns.quantity"),
        meta: { align: "right", cellClassName: styles.num, headerClassName: styles.num },
        cell: ({ row }) => formatQty(row.original.quantity),
      },
      {
        id: "minQuantity",
        accessorFn: (row) => row.min_quantity,
        header: t("dashboard.outOfStock.columns.minQuantity"),
        meta: { align: "right", cellClassName: styles.num, headerClassName: styles.num },
        cell: ({ row }) => formatQty(row.original.min_quantity),
      },
      {
        id: "lastPurchaseCost",
        accessorFn: (row) => row.last_purchase_cost ?? 0,
        header: t("dashboard.outOfStock.columns.lastPurchaseCost"),
        meta: { align: "right", cellClassName: styles.num, headerClassName: styles.num },
        cell: ({ row }) => formatOptionalCurrency(row.original.last_purchase_cost),
      },
      {
        id: "price",
        accessorFn: (row) => row.price,
        header: t("dashboard.outOfStock.columns.price"),
        meta: { align: "right", cellClassName: styles.num, headerClassName: styles.num },
        cell: ({ row }) => formatCurrency(row.original.price),
      },
      {
        id: "detectedAt",
        accessorFn: (row) => row.detected_at,
        header: t("dashboard.outOfStock.columns.detectedAt"),
        cell: ({ row }) => formatDateTime(row.original.detected_at),
      },
    ],
    [t],
  );
  const outOfStockError = outOfStockQuery.error
    ? formatAuthError(outOfStockQuery.error, t("dashboard.outOfStock.loadError"))
    : "";
  const outOfStockLoading = outOfStockQuery.isPending;

  const loading = dashboardDataQuery.isPending;
  const productsLoading = dashboardDataQuery.isPending;
  const paymentsLoading = dashboardDataQuery.isPending;
  const loadError = dashboardDataQuery.error
    ? formatAuthError(dashboardDataQuery.error, t("dashboard.errors.load"))
    : "";

  useEffect(() => {
    if (!token || !filtersReady) return;

    setStats(null);
    setProducts([]);
    setProductsTotals(null);
    setProductsTotal(0);
    setDiscountedProducts([]);
    setDiscountedProductsTotals(null);
    setDiscountedProductsTotal(0);
    setIncomePayments([]);
    setOutcomePayments([]);
    setIncomePaymentCategoryName(null);
    setOutcomePaymentCategoryName(null);
    setIncomePaymentsTotal(0);
    setOutcomePaymentsTotal(0);
  }, [dashboardQueryKey, filtersReady, token]);

  useEffect(() => {
    if (!token) {
      setStats(null);
      setProducts([]);
      setProductsTotals(null);
      setProductsTotal(0);
      setDiscountedProducts([]);
      setDiscountedProductsTotals(null);
      setDiscountedProductsTotal(0);
      setIncomePayments([]);
      setOutcomePayments([]);
      setIncomePaymentCategoryName(null);
      setOutcomePaymentCategoryName(null);
      setIncomePaymentsTotal(0);
      setOutcomePaymentsTotal(0);
      setError("");
      setProductsError("");
      setDiscountedProductsError("");
      setPaymentsError("");
      return;
    }

    setError(loadError);
    setProductsError(loadError);
    setDiscountedProductsError(loadError);
    setPaymentsError(loadError);

    const data = dashboardDataQuery.data;
    if (!data) return;

    const payments = data.payments;
    setStats(data.stats);
    setProducts(data.products);
    setProductsTotals(data.totals);
    setProductsTotal(data.total);
    setDiscountedProducts(data.discounted_products ?? []);
    setDiscountedProductsTotals(data.discounted_totals ?? null);
    setDiscountedProductsTotal(data.discounted_total ?? 0);
    setIncomePayments(payments.income_payments);
    setOutcomePayments(payments.outcome_payments);
    setIncomePaymentCategoryName(payments.income_payment_category_name);
    setOutcomePaymentCategoryName(payments.outcome_payment_category_name);
    setIncomePaymentsTotal(payments.income_payments_total);
    setOutcomePaymentsTotal(payments.outcome_payments_total);
  }, [dashboardDataQuery.data, loadError, token]);

  const exportProducts = () => {
    if (exportingProducts || !productsTotals) return;

    setExportingProducts(true);
    setProductsError("");

    try {
      exportDashboardProductsToExcel(
        products,
        productsTotals,
        t,
        formatDashboardPeriodLabel(periodPreset, customRange, t),
      );
    } catch (err: unknown) {
      setProductsError(formatAuthError(err, t("dashboard.products.exportError")));
    } finally {
      setExportingProducts(false);
    }
  };

  const exportDiscountedProducts = () => {
    if (exportingDiscountedProducts || !discountedProductsTotals) return;

    setExportingDiscountedProducts(true);
    setDiscountedProductsError("");

    try {
      const periodLabel = formatDashboardPeriodLabel(periodPreset, customRange, t);
      exportDashboardProductsToExcel(discountedProducts, discountedProductsTotals, t, periodLabel, {
        title: t("dashboard.discountedProducts.title", "Discounted products"),
        subtitle: `${periodLabel} · ${t("dashboard.discountedProducts.subtitle")}`,
        sheetName: t("dashboard.discountedProducts.title", "Discounted products"),
        filePrefix: "dashboard-discounted-products",
        includeWithoutDiscount: true,
      });
    } catch (err: unknown) {
      setDiscountedProductsError(
        formatAuthError(err, t("dashboard.discountedProducts.exportError")),
      );
    } finally {
      setExportingDiscountedProducts(false);
    }
  };

  const exportPayments = () => {
    if (exportingPayments) return;

    setExportingPayments(true);
    setPaymentsError("");

    try {
      exportDashboardPaymentsToExcel(
        incomePayments,
        outcomePayments,
        incomePaymentsTotal,
        outcomePaymentsTotal,
        incomePaymentCategoryName,
        outcomePaymentCategoryName,
        t,
        formatDashboardPeriodLabel(periodPreset, customRange, t),
      );
    } catch (err: unknown) {
      setPaymentsError(formatAuthError(err, t("dashboard.payments.exportError")));
    } finally {
      setExportingPayments(false);
    }
  };

  const exportOutOfStock = () => {
    if (exportingOutOfStock || outOfStockProducts.length === 0) return;

    setExportingOutOfStock(true);
    setOutOfStockExportError("");

    try {
      exportDashboardOutOfStockToExcel(
        outOfStockProducts,
        t,
        formatWarehouseFilterLabel(
          outOfStockLabelFilters.allStocks,
          outOfStockLabelFilters.stockIds,
          warehouseLabelWarehouses,
          t,
        ),
      );
    } catch (err: unknown) {
      setOutOfStockExportError(formatAuthError(err, t("dashboard.outOfStock.exportError")));
    } finally {
      setExportingOutOfStock(false);
    }
  };

  const topPartners = stats?.top_partners.map((entry) => ({
    name: entry.name,
    value: entry.count,
  })) ?? [];
  const topProducts = stats?.top_products ?? [];
  const topProductsChartHeightPx = topProductsChartHeight(topProducts);
  const displayCurrency = stats?.summary_currency ?? null;
  const formatChartCurrency = (value: number) => formatDashboardAmountText(value, displayCurrency);
  const currencyFilterValue = currencyFilter ? currencyFilterKey(currencyFilter) : "";

  const dashboardTabLabel = (tab: DashboardTab) => {
    if (tab === "totals") return t("dashboard.tabs.totals");
    if (tab === "payments") return t("dashboard.tabs.payments");
    if (tab === "products") return t("dashboard.tabs.products");
    if (tab === "discountedProducts") return t("dashboard.tabs.discountedProducts");
    return t("dashboard.tabs.outOfStock");
  };

  return (
    <div className={styles.page}>
      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>{t("dashboard.title")}</h1>
          <div className={styles.subtitle}>
            {loading
              ? t("common.loadingFromRegos")
              : [
                  formatDashboardPeriodLabel(periodPreset, customRange, t),
                  formatPartnerFilterLabel(allPartners, selectedPartnerIds, partners, t),
                  formatWarehouseFilterLabel(
                    warehouseLabelFilters.allStocks,
                    warehouseLabelFilters.stockIds,
                    warehouseLabelWarehouses,
                    t,
                  ),
                  canReadAllUsers
                    ? formatUserFilterLabel(
                        userLabelFilters.allUsers,
                        userLabelFilters.userIds,
                        userLabelUsers,
                        t,
                      )
                    : null,
                ]
                  .filter(Boolean)
                  .join(" · ")}
          </div>
        </div>
        <div className={styles.filters}>
          {(["today", "week", "month", "all"] as PresetPeriod[]).map((value) => (
            <button
              key={value}
              type="button"
              className={clsx(styles.filter, periodPreset === value && styles.filterActive)}
              onClick={() => {
                setPeriodPreset(value);
                setCustomRange(null);
              }}
            >
              {getPeriodLabel(value, t)}
            </button>
          ))}
          <button
            type="button"
            className={clsx(
              styles.filter,
              styles.filterMenu,
              periodPreset === "custom" && styles.filterActive,
            )}
            onClick={() => setPeriodModalOpen(true)}
          >
            <CalendarRange size={14} />
            {t("dashboard.period")}
          </button>
          <button
            type="button"
            className={clsx(styles.filter, styles.filterMenu)}
            onClick={() => setPartnerModalOpen(true)}
          >
            <Users size={14} />
            {formatPartnerFilterLabel(allPartners, selectedPartnerIds, partners, t)}
          </button>
          {canChangeWarehouse ? (
            <button
              type="button"
              className={clsx(styles.filter, styles.filterMenu)}
              onClick={() => setWarehouseModalOpen(true)}
            >
              <Warehouse size={14} />
              {formatWarehouseFilterLabel(allStocks, selectedStockIds, warehouses, t)}
            </button>
          ) : (
            <span className={clsx(styles.filter, styles.filterMenu)}>
              <Warehouse size={14} />
              {formatWarehouseFilterLabel(
                warehouseLabelFilters.allStocks,
                warehouseLabelFilters.stockIds,
                warehouseLabelWarehouses,
                t,
              )}
            </span>
          )}
          {canReadAllUsers ? (
            <button
              type="button"
              className={clsx(styles.filter, styles.filterMenu)}
              onClick={() => setUserModalOpen(true)}
            >
              <UserRound size={14} />
              {formatUserFilterLabel(allUsers, selectedUserIds, attachedUsers, t)}
            </button>
          ) : null}
          {currencyFilterOptions.length > 0 && (
            <label className={clsx(styles.filter, styles.filterMenu, styles.currencyFilter)}>
              <Coins size={14} />
              <select
                className={styles.currencyFilterSelect}
                value={currencyFilterValue}
                onChange={(event) => {
                  const next = parseCurrencyFilterKey(event.target.value);
                  if (next) setCurrencyFilter(next);
                }}
                aria-label={t("dashboard.currencyFilter.label", "Currency")}
              >
                {currencyFilterOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </div>

      <div className={styles.dashboardTabs} role="tablist" aria-label={t("dashboard.tabs.label")}>
        {DASHBOARD_TABS.map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            id={`dashboard-tab-${tab}`}
            className={clsx(styles.dashboardTab, activeTab === tab && styles.dashboardTabActive)}
            aria-selected={activeTab === tab}
            aria-controls={`dashboard-panel-${tab}`}
            onClick={() => setActiveTab(tab)}
          >
            {dashboardTabLabel(tab)}
          </button>
        ))}
      </div>

      <DashboardPeriodModal
        open={periodModalOpen}
        onClose={() => setPeriodModalOpen(false)}
        initialRange={periodModalRange}
        onApply={(range) => {
          setCustomRange(range);
          setPeriodPreset("custom");
        }}
      />
      <DashboardPartnersModal
        open={partnerModalOpen}
        onClose={() => setPartnerModalOpen(false)}
        partners={partners}
        allPartners={allPartners}
        selectedPartnerIds={selectedPartnerIds}
        onApply={({ allPartners: nextAllPartners, partnerIds }) => {
          setAllPartners(nextAllPartners);
          setSelectedPartnerIds(partnerIds);
        }}
      />
      {canReadAllUsers ? (
        <DashboardUsersModal
          open={userModalOpen}
          onClose={() => setUserModalOpen(false)}
          users={attachedUsers}
          allUsers={allUsers}
          selectedUserIds={selectedUserIds}
          onApply={({ allUsers: nextAllUsers, userIds }) => {
            setAllUsers(nextAllUsers);
            setSelectedUserIds(userIds);
          }}
        />
      ) : null}
      {canChangeWarehouse ? (
        <>
          <DashboardWarehousesModal
            open={warehouseModalOpen}
            onClose={() => setWarehouseModalOpen(false)}
            warehouses={warehouses}
            allStocks={allStocks}
            selectedStockIds={selectedStockIds}
            onApply={({ allStocks: nextAllStocks, stockIds }) => {
              setAllStocks(nextAllStocks);
              setSelectedStockIds(stockIds);
            }}
          />
          <DashboardWarehousesModal
            open={outOfStockWarehouseModalOpen}
            onClose={() => setOutOfStockWarehouseModalOpen(false)}
            warehouses={warehouses}
            allStocks={outOfStockAllStocks}
            selectedStockIds={outOfStockSelectedStockIds}
            onApply={({ allStocks: nextAllStocks, stockIds }) => {
              setOutOfStockAllStocks(nextAllStocks);
              setOutOfStockSelectedStockIds(stockIds);
            }}
          />
        </>
      ) : null}

      {error && <div className={styles.empty}>{error}</div>}

      {activeTab === "totals" ? (
        <div
          id="dashboard-panel-totals"
          role="tabpanel"
          aria-labelledby="dashboard-tab-totals"
          className={styles.dashboardPanel}
        >
      <div className={styles.totalsWidget}>
        <div className={styles.totalsHeader}>
          <div className={styles.totalsTitle}>{t("dashboard.totals.title")}</div>
          <div className={styles.totalsSub}>{t("dashboard.totals.subtitle")}</div>
        </div>
        <div className={styles.totalsGrid}>
          <div className={styles.totalItem}>
            <div className={styles.totalLabel}>{t("dashboard.totals.totalSales")}</div>
            <DashboardAmount
              amount={stats?.net_sales_total ?? 0}
              currency={displayCurrency}
              loading={loading}
              className={styles.totalValue}
            />
          </div>
          <div className={styles.totalItem}>
            <div className={styles.totalLabel}>{t("dashboard.totals.totalCost")}</div>
            <DashboardInlineAmount
              amount={stats?.net_cost_total ?? 0}
              currency={displayCurrency}
              loading={loading}
              className={styles.totalValue}
            />
          </div>
          <div className={styles.totalItem}>
            <div className={styles.totalLabel}>{t("dashboard.totals.grossProfit")}</div>
            <DashboardInlineAmount
              amount={stats?.net_gross_profit ?? 0}
              currency={displayCurrency}
              loading={loading}
              className={styles.totalValue}
            />
          </div>
        </div>
      </div>

      <div className={styles.kpis}>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.grossSales")}</div>
          <DashboardAmount
            amount={stats?.sales_total ?? 0}
            currency={displayCurrency}
            loading={loading}
            className={styles.kpiValue}
          />
          <div className={styles.kpiDelta}>
            {loading
              ? "…"
              : t("dashboard.kpi.transactions", undefined, { n: stats?.transaction_count ?? 0 })}
          </div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.grossCost")}</div>
          <DashboardInlineAmount
            amount={stats?.cost_total ?? 0}
            currency={displayCurrency}
            loading={loading}
            className={styles.kpiValue}
          />
          <div className={styles.kpiDelta}>{t("dashboard.kpi.beforeRefunds")}</div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.grossProfit")}</div>
          <DashboardInlineAmount
            amount={stats?.gross_profit ?? 0}
            currency={displayCurrency}
            loading={loading}
            className={styles.kpiValue}
          />
          <div className={styles.kpiDelta}>{t("dashboard.kpi.beforeRefunds")}</div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.refunds")}</div>
          <DashboardAmount
            amount={stats?.refunds_total ?? 0}
            currency={displayCurrency}
            loading={loading}
            className={styles.kpiValue}
          />
          <div className={styles.kpiDelta}>
            {loading
              ? "…"
              : t("dashboard.kpi.returnsCost", undefined, {
                  n: stats?.refund_count ?? 0,
                  cost: formatDashboardAmountText(stats?.refunds_cost_total ?? 0, displayCurrency),
                })}
          </div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.incomePayments")}</div>
          <DashboardAmount
            amount={stats?.income_payments_total ?? 0}
            currency={displayCurrency}
            loading={loading}
            className={styles.kpiValue}
          />
          <div className={styles.kpiDelta}>
            {stats?.income_payment_category_name ?? t("dashboard.kpi.noIncomeCategory")}
          </div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.outcomePayments")}</div>
          <DashboardAmount
            amount={stats?.outcome_payments_total ?? 0}
            currency={displayCurrency}
            loading={loading}
            className={styles.kpiValue}
          />
          <div className={styles.kpiDelta}>
            {stats?.outcome_payment_category_name ?? t("dashboard.kpi.noRefundCategory")}
          </div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.itemsSold")}</div>
          <div className={styles.kpiValue}>
            {loading ? "—" : stats?.items_sold ?? 0}
          </div>
          <div className={styles.kpiDelta}>
            {loading
              ? "…"
              : t("dashboard.kpi.avgBasket", undefined, {
                  amount: formatDashboardAmountText(stats?.avg_basket ?? 0, displayCurrency),
                })}
          </div>
        </div>
        <div className={styles.kpi}>
          <div className={styles.kpiLabel}>{t("dashboard.kpi.allTimeSales")}</div>
          <div className={styles.kpiValue}>
            {loading ? "—" : stats?.sales_count_total ?? 0}
          </div>
          <div className={styles.kpiDelta}>{t("dashboard.kpi.transactionsInRegos")}</div>
        </div>
      </div>

      <div className={styles.charts}>
        <div className={styles.card}>
          <div className={styles.cardTitle}>{t("dashboard.charts.salesCostProfit")}</div>
          <div className={styles.cardSub}>{t("dashboard.charts.dailyTotals")}</div>
          <ResponsiveContainer width="100%" height={260}>
            <LineChart data={stats?.days ?? []} margin={{ left: -12, right: 8, top: 8 }}>
              <CartesianGrid stroke="#eef0f6" vertical={false} />
              <XAxis dataKey="day" stroke="#8a93a6" fontSize={12} tickLine={false} axisLine={false} />
              <YAxis stroke="#8a93a6" fontSize={12} tickLine={false} axisLine={false} />
              <Tooltip
                formatter={(v: number) => formatChartCurrency(v)}
                contentStyle={{
                  borderRadius: 10,
                  border: "1px solid #e3e6ee",
                  fontSize: 12,
                }}
              />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Line type="monotone" dataKey="sales" name={t("dashboard.charts.sales")} stroke="#4f46e5" strokeWidth={2.5} dot={{ r: 3 }} />
              <Line type="monotone" dataKey="cost" name={t("dashboard.charts.cost")} stroke="#f59e0b" strokeWidth={2} dot={{ r: 3 }} />
              <Line type="monotone" dataKey="profit" name={t("dashboard.charts.profit")} stroke="#10b981" strokeWidth={2} dot={{ r: 3 }} />
            </LineChart>
          </ResponsiveContainer>
        </div>

        <div className={styles.card}>
          <div className={styles.cardTitle}>{t("dashboard.charts.topPartners")}</div>
          <div className={styles.cardSub}>{t("dashboard.charts.byTransactionCount")}</div>
          {topPartners.length === 0 && !loading ? (
            <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "80px 0", textAlign: "center" }}>
              {t("dashboard.charts.noSales")}
            </div>
          ) : (
            <>
              <ResponsiveContainer width="100%" height={260}>
                <PieChart>
                  <Pie
                    data={topPartners}
                    dataKey="value"
                    nameKey="name"
                    innerRadius={60}
                    outerRadius={90}
                    paddingAngle={3}
                  >
                    {topPartners.map((_, i) => (
                      <Cell key={i} fill={COLORS[i % COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip
                    contentStyle={{ borderRadius: 10, border: "1px solid #e3e6ee", fontSize: 12 }}
                  />
                </PieChart>
              </ResponsiveContainer>
              <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 12, fontSize: 12, color: "var(--color-text-muted)" }}>
                {topPartners.map((entry, i) => (
                  <span key={entry.name}>
                    ● <span style={{ color: COLORS[i % COLORS.length] }}>{entry.name}</span> {entry.value}
                  </span>
                ))}
              </div>
            </>
          )}
        </div>
      </div>

      <div className={styles.row2}>
        <div className={styles.card}>
          <div className={styles.cardTitle}>{t("dashboard.charts.bestSellers")}</div>
          <div className={styles.cardSub}>{formatDashboardPeriodLabel(periodPreset, customRange, t)}</div>
          {(topProducts.length ?? 0) === 0 && !loading ? (
            <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "80px 0", textAlign: "center" }}>
              {t("dashboard.charts.noSales")}
            </div>
          ) : isNarrow ? (
            <>
              <TopProductsRevenueList
                products={topProducts}
                displayCurrency={displayCurrency}
              />
              <div className={styles.cardSection}>
                <BestSellersSection
                  products={stats?.top_products ?? []}
                  loading={loading}
                  t={t}
                  showTitle={false}
                />
              </div>
            </>
          ) : (
            <ResponsiveContainer width="100%" height={topProductsChartHeightPx}>
              <BarChart
                data={topProducts.map((item) => ({
                  name: item.name,
                  revenue: +item.revenue.toFixed(2),
                }))}
                layout="vertical"
                margin={{ left: 4, right: 16, top: 8, bottom: 8 }}
                barCategoryGap={20}
              >
                <CartesianGrid stroke="#eef0f6" horizontal={false} />
                <XAxis type="number" stroke="#8a93a6" fontSize={12} tickLine={false} axisLine={false} />
                <YAxis
                  type="category"
                  dataKey="name"
                  stroke="#8a93a6"
                  tickLine={false}
                  axisLine={false}
                  width={TOP_PRODUCT_LABEL_WIDTH}
                  tick={ProductRevenueYAxisTick}
                />
                <Tooltip
                  formatter={(v: number) => formatChartCurrency(v)}
                  contentStyle={{ borderRadius: 10, border: "1px solid #e3e6ee", fontSize: 12 }}
                />
                <Bar dataKey="revenue" radius={[0, 6, 6, 0]}>
                  {topProducts.map((_, i) => (
                    <Cell key={i} fill={COLORS[i % COLORS.length]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>

        {!isNarrow && (
          <div className={styles.card}>
            <BestSellersSection products={stats?.top_products ?? []} loading={loading} t={t} />
          </div>
        )}
      </div>
        </div>
      ) : null}

      {activeTab === "payments" ? (
        <div
          id="dashboard-panel-payments"
          role="tabpanel"
          aria-labelledby="dashboard-tab-payments"
          className={styles.dashboardPanel}
        >
          <div className={styles.cardTitle}>{t("dashboard.tabs.payments")}</div>
          <div className={styles.cardSub}>
            {formatDashboardPeriodLabel(periodPreset, customRange, t)}
            {loadedPaymentsCount > 0
              ? paymentsSearchQuery
                ? ` · ${t("dashboard.payments.shown", undefined, {
                    n: filteredPaymentsCount,
                    m: loadedPaymentsCount,
                  })}`
                : ` · ${loadedPaymentsCount}`
              : ""}
          </div>
          {loadedPaymentsCount > 0 && (
            <div className={styles.productsToolbar}>
              <div className={styles.productsSearch}>
                <Search size={16} className={styles.productsSearchIcon} />
                <input
                  className={styles.productsSearchInput}
                  type="search"
                  placeholder={t("dashboard.payments.searchPlaceholder")}
                  value={paymentsSearch}
                  onChange={(event) => setPaymentsSearch(event.target.value)}
                  aria-label={t("dashboard.payments.searchAria")}
                />
              </div>
              <button
                type="button"
                className={styles.exportButton}
                onClick={exportPayments}
                disabled={exportingPayments || paymentsLoading}
              >
                <Download size={14} />
                {exportingPayments
                  ? t("dashboard.payments.exporting")
                  : t("dashboard.payments.exportExcel")}
              </button>
            </div>
          )}
          {paymentsError && <div className={styles.empty}>{paymentsError}</div>}
          <div className={clsx(styles.row2, styles.paymentsSection)}>
            <div className={styles.card}>
              <div className={styles.cardTitle}>{t("dashboard.payments.income")}</div>
              <div className={styles.cardSub}>
                {incomePaymentCategoryName
                  ? t("dashboard.payments.category", undefined, { name: incomePaymentCategoryName })
                  : t("dashboard.kpi.noIncomeCategory")}
              </div>
              {incomePayments.length === 0 && !paymentsLoading && !paymentsError ? (
                <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
                  {t("dashboard.payments.empty")}
                </div>
              ) : filteredIncomePayments.length === 0 && !paymentsLoading ? (
                <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
                  {t("dashboard.payments.emptySearch")}
                </div>
              ) : paymentsLoading && incomePayments.length === 0 ? (
                <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
                  {t("dashboard.payments.loading")}
                </div>
              ) : (
                <DashboardPaymentTable payments={filteredIncomePayments} t={t} />
              )}
            </div>

            <div className={styles.card}>
              <div className={styles.cardTitle}>{t("dashboard.payments.outcome")}</div>
              <div className={styles.cardSub}>
                {outcomePaymentCategoryName
                  ? t("dashboard.payments.category", undefined, { name: outcomePaymentCategoryName })
                  : t("dashboard.kpi.noRefundCategory")}
              </div>
              {outcomePayments.length === 0 && !paymentsLoading && !paymentsError ? (
                <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
                  {t("dashboard.payments.empty")}
                </div>
              ) : filteredOutcomePayments.length === 0 && !paymentsLoading ? (
                <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
                  {t("dashboard.payments.emptySearch")}
                </div>
              ) : paymentsLoading && outcomePayments.length === 0 ? (
                <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
                  {t("dashboard.payments.loading")}
                </div>
              ) : (
                <DashboardPaymentTable payments={filteredOutcomePayments} t={t} />
              )}
            </div>
          </div>
        </div>
      ) : null}

      {activeTab === "products" ? (
        <DashboardProductsPanel
          tabId="products"
          copyPrefix="dashboard.products"
          periodLabel={formatDashboardPeriodLabel(periodPreset, customRange, t)}
          products={products}
          totals={productsTotals}
          total={productsTotal}
          search={productsSearch}
          onSearchChange={setProductsSearch}
          loading={productsLoading}
          error={productsError}
          exporting={exportingProducts}
          onExport={exportProducts}
          t={t}
        />
      ) : null}

      {activeTab === "discountedProducts" ? (
        <DashboardProductsPanel
          tabId="discountedProducts"
          copyPrefix="dashboard.discountedProducts"
          periodLabel={formatDashboardPeriodLabel(periodPreset, customRange, t)}
          products={discountedProducts}
          totals={discountedProductsTotals}
          total={discountedProductsTotal}
          search={discountedProductsSearch}
          onSearchChange={setDiscountedProductsSearch}
          loading={productsLoading}
          error={discountedProductsError}
          exporting={exportingDiscountedProducts}
          onExport={exportDiscountedProducts}
          t={t}
        />
      ) : null}

      {activeTab === "outOfStock" ? (
        <div
          id="dashboard-panel-outOfStock"
          role="tabpanel"
          aria-labelledby="dashboard-tab-outOfStock"
          className={clsx(styles.dashboardPanel, styles.card, styles.productsCard)}
        >
          <div className={styles.cardTitle}>{t("dashboard.outOfStock.title")}</div>
          <div className={styles.cardSub}>
            {outOfStockProducts.length > 0
              ? outOfStockSearchQuery
                ? t("dashboard.outOfStock.shown", undefined, {
                    n: filteredOutOfStockProducts.length,
                    m: outOfStockProducts.length,
                  })
                : String(outOfStockProducts.length)
              : ""}
          </div>
          <div className={styles.productsToolbar}>
            {canChangeWarehouse ? (
              <button
                type="button"
                className={styles.exportButton}
                onClick={() => setOutOfStockWarehouseModalOpen(true)}
              >
                <Warehouse size={14} />
                {formatWarehouseFilterLabel(
                  outOfStockAllStocks,
                  outOfStockSelectedStockIds,
                  warehouses,
                  t,
                )}
              </button>
            ) : (
              <span className={styles.exportButton}>
                <Warehouse size={14} />
                {formatWarehouseFilterLabel(
                  outOfStockLabelFilters.allStocks,
                  outOfStockLabelFilters.stockIds,
                  warehouseLabelWarehouses,
                  t,
                )}
              </span>
            )}
            {outOfStockProducts.length > 0 && (
              <div className={styles.productsSearch}>
                <Search size={16} className={styles.productsSearchIcon} />
                <input
                  className={styles.productsSearchInput}
                  type="search"
                  placeholder={t("dashboard.outOfStock.searchPlaceholder")}
                  value={outOfStockSearch}
                  onChange={(event) => setOutOfStockSearch(event.target.value)}
                  aria-label={t("dashboard.outOfStock.searchAria")}
                />
              </div>
            )}
            {outOfStockProducts.length > 0 && (
              <button
                type="button"
                className={styles.exportButton}
                onClick={exportOutOfStock}
                disabled={exportingOutOfStock || outOfStockLoading}
              >
                <Download size={14} />
                {exportingOutOfStock
                  ? t("dashboard.outOfStock.exporting")
                  : t("dashboard.outOfStock.exportExcel")}
              </button>
            )}
          </div>
          {(outOfStockError || outOfStockExportError) && (
            <div className={styles.empty}>{outOfStockError || outOfStockExportError}</div>
          )}
          {outOfStockLoading && outOfStockProducts.length === 0 ? (
            <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
              {t("dashboard.outOfStock.loading")}
            </div>
          ) : filteredOutOfStockProducts.length === 0 && !outOfStockLoading && !outOfStockError ? (
            <div style={{ color: "var(--color-text-muted)", fontSize: 13, padding: "24px 0" }}>
              {outOfStockSearchQuery
                ? t("dashboard.outOfStock.emptySearch")
                : t("dashboard.outOfStock.empty")}
            </div>
          ) : (
            <div className={styles.productsTableWrap}>
              <DataTable
                tableKey="dashboard.outOfStock"
                data={filteredOutOfStockProducts}
                columns={outOfStockColumns}
                className={styles.productsTable}
                getRowId={(row) => `${row.product_id}-${row.stock_id}`}
              />
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}
