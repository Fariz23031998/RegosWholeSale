import { useEffect, useState } from "react";
import { useLanguage } from "@/contexts/LanguageContext";
import { Modal } from "@/components/posui/Modal";
import { testLabelCustomVariables } from "@/lib/label-templates-api";
import { formatAuthError, useAuth } from "@/store/auth";
import {
  LABEL_PLACEHOLDERS,
  type LabelCustomVariable,
  type LabelCustomVariableTestResult,
} from "@/types/label-templates";
import styles from "./ReceiptTemplates.module.css";
import pageStyles from "@/routes/settings.module.css";

const NAME_RE = /^[a-z_][a-z0-9_]{0,39}$/;
const RESERVED_NAMES = new Set<string>([...LABEL_PLACEHOLDERS, "logos", "item"]);
const ITEM_FIELDS = LABEL_PLACEHOLDERS.filter((field) => !field.endsWith("_src"));

type Props = {
  open: boolean;
  variable: LabelCustomVariable | null;
  /** Variables listed before this one; their values are available on `item`. */
  previous: LabelCustomVariable[];
  takenNames: string[];
  saving: boolean;
  onClose: () => void;
  onSave: (variable: LabelCustomVariable) => void;
};

export function createLabelCustomVariable(): LabelCustomVariable {
  return {
    id: crypto.randomUUID(),
    name: "",
    code: 'return [item.brand, item.size, item.color].filter(Boolean).join(" / ");',
    enabled: true,
  };
}

export function LabelCustomVariableModal({
  open,
  variable,
  previous,
  takenNames,
  saving,
  onClose,
  onSave,
}: Props) {
  const { t } = useLanguage();
  const token = useAuth((state) => state.accessToken);
  const [draft, setDraft] = useState<LabelCustomVariable | null>(null);
  const [productId, setProductId] = useState("");
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<LabelCustomVariableTestResult | null>(null);
  const [testError, setTestError] = useState("");

  useEffect(() => {
    if (!open || !variable) return;
    setDraft({ ...variable });
    setTestResult(null);
    setTestError("");
  }, [open, variable]);

  if (!draft) return null;

  const name = draft.name.trim();
  const nameError = !name
    ? ""
    : !NAME_RE.test(name)
      ? t(
          "settings.labelTemplates.customVariables.errors.name",
          'Use lowercase letters, digits and "_", starting with a letter or "_".',
        )
      : RESERVED_NAMES.has(name)
        ? t("settings.labelTemplates.customVariables.errors.reserved", "This is a built-in field name.")
        : takenNames.includes(name)
          ? t("settings.labelTemplates.customVariables.errors.duplicate", "This name is already used.")
          : "";
  const canSave = Boolean(name) && !nameError && draft.code.trim().length > 0 && !saving;

  const runTest = async () => {
    if (!token || !name || nameError) return;
    setTesting(true);
    setTestError("");
    setTestResult(null);
    try {
      const parsedId = Number(productId.trim());
      const response = await testLabelCustomVariables(token, {
        custom_variables: [...previous, { ...draft, name, enabled: true }],
        product_id: productId.trim() && Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null,
      });
      setTestResult(response.results.find((item) => item.name === name) ?? null);
    } catch (err: unknown) {
      setTestError(
        formatAuthError(
          err,
          t("settings.labelTemplates.customVariables.errors.test", "Failed to test the variable"),
        ),
      );
    } finally {
      setTesting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={t("settings.labelTemplates.customVariables.editTitle", "Custom variable")}
    >
      <div className={pageStyles.formGrid}>
        <label className={pageStyles.field}>
          <span className={pageStyles.label}>
            {t("settings.labelTemplates.customVariables.name", "Variable name")}
          </span>
          <input
            className={pageStyles.input}
            value={draft.name}
            placeholder="brand_size"
            disabled={saving}
            onChange={(event) => setDraft({ ...draft, name: event.target.value })}
          />
          {nameError ? <span className={pageStyles.note}>{nameError}</span> : null}
        </label>
        <label className={styles.toggleRow}>
          <input
            type="checkbox"
            checked={draft.enabled}
            disabled={saving}
            onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })}
          />
          <span>{t("settings.labelTemplates.customVariables.enabled", "Enabled")}</span>
        </label>
        <div className={styles.codeField}>
          <span className={pageStyles.label}>
            {t("settings.labelTemplates.customVariables.code", "JavaScript: body of function (item)")}
          </span>
          <textarea
            className={styles.codeArea}
            style={{ minHeight: 180 }}
            spellCheck={false}
            value={draft.code}
            disabled={saving}
            onChange={(event) => setDraft({ ...draft, code: event.target.value })}
          />
        </div>
        <p className={pageStyles.sectionDesc}>
          {t(
            "settings.labelTemplates.customVariables.codeHint",
            "Return a value; it is printed as text. Available: {{fields}}. Variables listed above this one are also on item.",
            {
              fields: [...ITEM_FIELDS, ...previous.map((item) => item.name)]
                .map((field) => `item.${field}`)
                .join(", "),
            },
          )}
        </p>
        <label className={pageStyles.field}>
          <span className={pageStyles.label}>
            {t(
              "settings.labelTemplates.customVariables.testProduct",
              "Test with product ID (empty = sample product)",
            )}
          </span>
          <input
            className={pageStyles.input}
            inputMode="numeric"
            value={productId}
            disabled={testing}
            onChange={(event) => setProductId(event.target.value.replace(/\D/g, ""))}
          />
        </label>
        {testError ? <p className={pageStyles.note}>{testError}</p> : null}
        {testResult ? (
          <p className={pageStyles.note}>
            {testResult.error
              ? t("settings.labelTemplates.customVariables.testFailed", "Error: {{error}}", {
                  error: testResult.error,
                })
              : t("settings.labelTemplates.customVariables.testValue", "Result: {{value}}", {
                  value: testResult.value === "" ? '""' : testResult.value,
                })}
          </p>
        ) : null}
        <div className={pageStyles.buttonRow}>
          <button
            type="button"
            className={pageStyles.btn}
            disabled={!canSave}
            onClick={() => onSave({ ...draft, name })}
          >
            {t("settings.labelTemplates.saveService", "Save")}
          </button>
          <button
            type="button"
            className={pageStyles.btnSecondary}
            disabled={testing || !name || Boolean(nameError) || !draft.code.trim()}
            onClick={() => void runTest()}
          >
            {t("settings.labelTemplates.customVariables.test", "Test")}
          </button>
          <button
            type="button"
            className={pageStyles.btnSecondary}
            disabled={saving}
            onClick={onClose}
          >
            {t("settings.labelTemplates.cancelEdit", "Cancel")}
          </button>
        </div>
      </div>
    </Modal>
  );
}
