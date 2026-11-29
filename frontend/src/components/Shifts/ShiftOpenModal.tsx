import { useEffect, useState } from "react";
import { Button } from "@/components/posui/Button";
import { useLanguage } from "@/contexts/LanguageContext";
import { fetchPaymentTypes } from "@/lib/payment-api";
import { openShift } from "@/lib/shifts-api";
import { formatAuthError, useAuth } from "@/store/auth";
import type { RegosCurrencyOption } from "@/types/settings";
import type { Shift } from "@/types/shifts";
import type { UserDetail } from "@/types/users";
import styles from "./Shifts.module.css";

type ShiftOpenModalProps = {
  open: boolean;
  onClose: () => void;
  onOpened?: (shift: Shift) => void;
  showEmployeePicker?: boolean;
  users?: UserDetail[];
};

function toNumber(value: string | number | null | undefined): number {
  if (value == null) return 0;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : 0;
}

function cashCurrenciesFromPaymentTypes(
  paymentTypes: Array<{ is_cash: boolean; currency?: RegosCurrencyOption | null }>,
): RegosCurrencyOption[] {
  const byId = new Map<number, RegosCurrencyOption>();
  for (const pt of paymentTypes) {
    if (!pt.is_cash || !pt.currency || typeof pt.currency.id !== "number") continue;
    if (pt.currency.id < 1) continue;
    byId.set(pt.currency.id, pt.currency);
  }
  return Array.from(byId.values()).sort((a, b) => a.id - b.id);
}

export function ShiftOpenModal({
  open,
  onClose,
  onOpened,
  showEmployeePicker = false,
  users = [],
}: ShiftOpenModalProps) {
  const { t } = useLanguage();
  const token = useAuth((s) => s.accessToken);
  const [cashCurrencies, setCashCurrencies] = useState<RegosCurrencyOption[]>([]);
  const [openAmounts, setOpenAmounts] = useState<Record<number, string>>({});
  const [openNotes, setOpenNotes] = useState("");
  const [openForUserId, setOpenForUserId] = useState<number | "">("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [loadingCurrencies, setLoadingCurrencies] = useState(false);

  useEffect(() => {
    if (!open || !token) return;
    let cancelled = false;
    setLoadingCurrencies(true);
    setError("");
    void fetchPaymentTypes(token)
      .then((res) => {
        if (cancelled) return;
        const currencies = cashCurrenciesFromPaymentTypes(res.payment_types);
        setCashCurrencies(currencies);
        setOpenAmounts(Object.fromEntries(currencies.map((c) => [c.id, "0"])));
      })
      .catch(() => {
        if (!cancelled) {
          setCashCurrencies([]);
          setOpenAmounts({});
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingCurrencies(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, token]);

  useEffect(() => {
    if (!open) {
      setOpenNotes("");
      setOpenForUserId("");
      setError("");
      setSaving(false);
    }
  }, [open]);

  if (!open) return null;

  const handleOpen = async () => {
    if (!token) return;
    const amounts = cashCurrencies.map((c) => ({
      currency_id: c.id,
      amount: toNumber(openAmounts[c.id] ?? "0"),
    }));
    if (!amounts.length) {
      setError(t("shifts.noCashCurrencies", "No cash currencies available."));
      return;
    }
    if (amounts.some((row) => row.amount < 0 || !Number.isFinite(row.amount))) return;
    setSaving(true);
    setError("");
    try {
      const shift = await openShift(token, {
        amounts,
        notes: openNotes.trim() || null,
        user_id: showEmployeePicker && openForUserId !== "" ? openForUserId : null,
      });
      onOpened?.(shift);
    } catch (err) {
      setError(formatAuthError(err) || t("shifts.saveError", "Failed to save shift"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={styles.modalOverlay} onClick={() => !saving && onClose()}>
      <div className={styles.modal} onClick={(e) => e.stopPropagation()}>
        <div className={styles.modalTitle}>{t("shifts.open", "Open shift")}</div>
        {error ? <div className={styles.error}>{error}</div> : null}
        <div className={styles.formGrid}>
          {showEmployeePicker ? (
            <label className={styles.fieldLabel}>
              {t("shifts.employee", "Employee")}
              <select
                className={styles.select}
                value={openForUserId === "" ? "" : String(openForUserId)}
                onChange={(e) =>
                  setOpenForUserId(e.target.value ? Number(e.target.value) : "")
                }
              >
                <option value="">{t("shifts.openForMe", "Myself")}</option>
                {users.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.display_name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <div className={styles.fieldLabel}>
            {t("shifts.startAmount", "Starting cash")}
            {loadingCurrencies ? (
              <div className={styles.muted}>{t("common.loading", "Loading…")}</div>
            ) : cashCurrencies.length === 0 ? (
              <div className={styles.muted}>
                {t("shifts.noCashCurrencies", "No cash currencies available.")}
              </div>
            ) : (
              <div className={styles.currencyAmountList}>
                {cashCurrencies.map((c) => (
                  <label key={c.id} className={styles.currencyAmountRow}>
                    <span>{c.code_chr || c.name}</span>
                    <input
                      className={styles.input}
                      type="number"
                      min={0}
                      step="0.01"
                      value={openAmounts[c.id] ?? "0"}
                      onChange={(e) =>
                        setOpenAmounts((prev) => ({
                          ...prev,
                          [c.id]: e.target.value,
                        }))
                      }
                    />
                  </label>
                ))}
              </div>
            )}
          </div>
          <label className={styles.fieldLabel}>
            {t("shifts.notes", "Notes")}
            <textarea
              className={styles.textarea}
              value={openNotes}
              onChange={(e) => setOpenNotes(e.target.value)}
            />
          </label>
        </div>
        <div className={styles.modalActions}>
          <Button type="button" variant="secondary" disabled={saving} onClick={onClose}>
            {t("common.cancel", "Cancel")}
          </Button>
          <Button
            type="button"
            disabled={saving || loadingCurrencies || cashCurrencies.length === 0}
            onClick={() => void handleOpen()}
          >
            {t("shifts.open", "Open shift")}
          </Button>
        </div>
      </div>
    </div>
  );
}
