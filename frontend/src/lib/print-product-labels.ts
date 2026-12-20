import { ApiError } from "@/lib/api";
import { renderLabelSheets } from "@/lib/label-template-engine";
import { printerNamesMatch } from "@/lib/label-templates-api";
import { fetchLabelRows, printProductLabels } from "@/lib/labels-api";
import type { LabelPrintEngine, LabelPrintResponse, LabelStation } from "@/types/label-templates";

export class ChooseLabelPrinterError extends Error {
  constructor() {
    super("choose-printer");
    this.name = "ChooseLabelPrinterError";
  }
}

export class RenderLabelError extends Error {
  constructor() {
    super("render");
    this.name = "RenderLabelError";
  }
}

export type LabelPrintTarget = {
  templateId: string;
  productIds: number[];
  copies: number;
  warehouseId?: number;
  priceTypeId?: number;
  useWarehouseQuantity?: boolean;
  /** When set (and not using warehouse quantity), expands each product by its copy count. */
  copiesByProductId?: Record<number, number>;
};

function clampLabelCopies(value: number): number {
  if (!Number.isFinite(value)) return 1;
  return Math.min(99, Math.max(1, Math.round(value)));
}

export function uniqueLabelProductIds(productIds: number[]): number[] {
  const seen = new Set<number>();
  const out: number[] = [];
  for (const id of productIds) {
    if (!Number.isInteger(id) || id <= 0 || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
  }
  return out;
}

function copiesForProduct(target: LabelPrintTarget, productId: number): number {
  if (target.copiesByProductId && productId in target.copiesByProductId) {
    return clampLabelCopies(target.copiesByProductId[productId] ?? 1);
  }
  return clampLabelCopies(target.copies);
}

export class NoLabelQuantityError extends Error {
  constructor() {
    super("no-quantity");
    this.name = "NoLabelQuantityError";
  }
}

function stationMatchesEngine(station: LabelStation, engine?: LabelPrintEngine): boolean {
  if (!engine) return true;
  const stationEngine: LabelPrintEngine = station.engine === "bartender" ? "bartender" : "html";
  return stationEngine === engine;
}

export function stationsForPrinter(
  stations: LabelStation[],
  printerName: string,
  engine?: LabelPrintEngine,
): LabelStation[] {
  if (!printerName.trim()) return [];
  return stations.filter(
    (station) =>
      stationMatchesEngine(station, engine) &&
      station.printers.some(
        (printer) =>
          printer.enabled &&
          printer.kind === "label" &&
          printerNamesMatch(printer.name, printerName),
      ),
  );
}

export function labelPrinterNames(
  stations: LabelStation[],
  engine?: LabelPrintEngine,
): string[] {
  const names: string[] = [];
  const seen = new Set<string>();
  for (const station of stations) {
    if (!stationMatchesEngine(station, engine)) continue;
    for (const printer of station.printers) {
      if (!printer.enabled || printer.kind !== "label") continue;
      const name = printer.name.trim();
      const key = name.toLowerCase();
      if (!name || seen.has(key)) continue;
      seen.add(key);
      names.push(name);
    }
  }
  return names;
}

function labelJobBody(target: LabelPrintTarget) {
  return {
    template_id: target.templateId || null,
    product_ids: target.productIds,
    copies: target.copies,
    warehouse_id: target.warehouseId,
    price_type_id: target.priceTypeId,
    use_warehouse_quantity: Boolean(target.useWarehouseQuantity),
  };
}

export async function printLabelsWithService(
  token: string,
  target: LabelPrintTarget & {
    printerName: string;
    stationId: string;
    printerOverride: string;
    stations: LabelStation[];
    engine?: LabelPrintEngine;
  },
): Promise<LabelPrintResponse> {
  const productIds = uniqueLabelProductIds(target.productIds);
  const labelNames = labelPrinterNames(target.stations, target.engine);
  const matchingStations = stationsForPrinter(target.stations, target.printerName, target.engine);
  const matched = matchingStations.length > 0;
  if (!matched && labelNames.length > 1 && !target.printerOverride) {
    throw new ChooseLabelPrinterError();
  }
  const stationIsValid = matchingStations.some((station) => station.station_id === target.stationId);
  const copiesByProductId =
    target.copiesByProductId && !target.useWarehouseQuantity
      ? Object.fromEntries(productIds.map((id) => [id, copiesForProduct(target, id)]))
      : undefined;
  try {
    return await printProductLabels(token, {
      ...labelJobBody({ ...target, productIds }),
      copies_by_product_id: copiesByProductId,
      station_id: stationIsValid ? target.stationId : null,
      printer_name: !matched && target.printerOverride ? target.printerOverride : target.printerName || null,
    });
  } catch (err) {
    if (err instanceof ApiError && err.code === "NO_LABEL_QUANTITY") {
      throw new NoLabelQuantityError();
    }
    throw err;
  }
}

export async function renderLabelsInBrowser(token: string, target: LabelPrintTarget): Promise<string> {
  const productIds = uniqueLabelProductIds(target.productIds);
  const response = await fetchLabelRows(token, labelJobBody({ ...target, productIds }));
  const rows = response.rows.flatMap((row, index) => {
    const productId = productIds[index];
    const count = target.useWarehouseQuantity
      ? Math.min(99, Math.max(0, response.quantities?.[index] ?? 0))
      : productId != null && target.copiesByProductId
        ? copiesForProduct(target, productId)
        : Math.min(99, Math.max(1, target.copies));
    return Array.from({ length: count }, () => row);
  });
  if (rows.length === 0) {
    throw new NoLabelQuantityError();
  }
  try {
    return renderLabelSheets(
      {
        html: response.html,
        css: response.css,
        paper: { width_mm: response.width_mm, height_mm: response.height_mm },
        logos: response.logos ?? [],
      },
      rows,
    );
  } catch {
    throw new RenderLabelError();
  }
}
