import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LabelStation } from "@/types/label-templates";

vi.mock("@/lib/labels-api", () => ({
  fetchLabelRows: vi.fn(),
  printProductLabels: vi.fn(),
}));

import { ApiError } from "@/lib/api";
import { fetchLabelRows, printProductLabels } from "@/lib/labels-api";
import {
  ChooseLabelPrinterError,
  NoLabelQuantityError,
  printLabelsWithService,
} from "./print-product-labels";

function station(id: string, printerName: string): LabelStation {
  return {
    station_id: id,
    station_name: id,
    location_id: null,
    online: true,
    matches_printer: false,
    printers: [{ name: printerName, kind: "label", enabled: true }],
  };
}

const baseTarget = {
  templateId: "tpl-1",
  productIds: [101, 102, 101],
  copies: 1,
  warehouseId: 11,
  priceTypeId: 22,
  printerName: "Labels",
  stationId: "pc-1",
  printerOverride: "",
  stations: [station("pc-1", "Labels")],
};

describe("printLabelsWithService", () => {
  beforeEach(() => {
    vi.mocked(printProductLabels).mockReset();
    vi.mocked(fetchLabelRows).mockReset();
    vi.mocked(printProductLabels).mockResolvedValue({ job_ids: ["a"], delivered: 1, pending: 0 });
  });

  it("sends one print request without rows preflight or rendered pages", async () => {
    await printLabelsWithService("token", baseTarget);

    expect(fetchLabelRows).not.toHaveBeenCalled();
    expect(printProductLabels).toHaveBeenCalledTimes(1);
    const body = vi.mocked(printProductLabels).mock.calls[0][1];
    expect(body).toMatchObject({
      template_id: "tpl-1",
      product_ids: [101, 102],
      copies: 1,
      warehouse_id: 11,
      price_type_id: 22,
      use_warehouse_quantity: false,
      station_id: "pc-1",
      printer_name: "Labels",
    });
    expect(body.html_pages).toBeUndefined();
    expect(body.copies_by_product_id).toBeUndefined();
  });

  it("sends mixed per-product copies in a single request", async () => {
    await printLabelsWithService("token", {
      ...baseTarget,
      copiesByProductId: { 101: 3, 102: 250 },
    });

    expect(printProductLabels).toHaveBeenCalledTimes(1);
    expect(vi.mocked(printProductLabels).mock.calls[0][1].copies_by_product_id).toEqual({
      101: 3,
      102: 99,
    });
  });

  it("ignores per-product copies when using warehouse quantity", async () => {
    await printLabelsWithService("token", {
      ...baseTarget,
      useWarehouseQuantity: true,
      copiesByProductId: { 101: 3 },
    });

    const body = vi.mocked(printProductLabels).mock.calls[0][1];
    expect(body.use_warehouse_quantity).toBe(true);
    expect(body.copies_by_product_id).toBeUndefined();
  });

  it("maps the backend no-quantity error", async () => {
    vi.mocked(printProductLabels).mockRejectedValue(
      new ApiError(400, "No labels to print", "NO_LABEL_QUANTITY"),
    );

    await expect(printLabelsWithService("token", baseTarget)).rejects.toBeInstanceOf(
      NoLabelQuantityError,
    );
  });

  it("returns the queued count when no station is online", async () => {
    vi.mocked(printProductLabels).mockResolvedValue({ job_ids: ["a"], delivered: 0, pending: 1 });

    await expect(printLabelsWithService("token", baseTarget)).resolves.toEqual({
      job_ids: ["a"],
      delivered: 0,
      pending: 1,
    });
  });

  it("rethrows other API errors unchanged", async () => {
    const error = new ApiError(409, "Label printer not connected", "LABEL_PRINTER_MISMATCH");
    vi.mocked(printProductLabels).mockRejectedValue(error);

    await expect(printLabelsWithService("token", baseTarget)).rejects.toBe(error);
  });

  it("asks to choose a printer when several are connected and none match", async () => {
    await expect(
      printLabelsWithService("token", {
        ...baseTarget,
        printerName: "Shelf",
        stations: [station("a", "Alpha"), station("b", "Beta")],
      }),
    ).rejects.toBeInstanceOf(ChooseLabelPrinterError);
    expect(printProductLabels).not.toHaveBeenCalled();
  });

  it("uses the printer override and drops an unknown station", async () => {
    await printLabelsWithService("token", {
      ...baseTarget,
      printerName: "Shelf",
      stationId: "missing",
      printerOverride: "Alpha",
      stations: [station("a", "Alpha"), station("b", "Beta")],
    });

    const body = vi.mocked(printProductLabels).mock.calls[0][1];
    expect(body.printer_name).toBe("Alpha");
    expect(body.station_id).toBeNull();
  });

  it("filters stations by engine when BarTender mode is active", async () => {
    const htmlStation: LabelStation = {
      ...station("html-pc", "Alpha"),
      engine: "html",
    };
    const btStation: LabelStation = {
      ...station("bt-pc", "Labels"),
      engine: "bartender",
    };

    await printLabelsWithService("token", {
      ...baseTarget,
      stationId: "bt-pc",
      stations: [htmlStation, btStation],
      engine: "bartender",
    });

    const body = vi.mocked(printProductLabels).mock.calls[0][1];
    expect(body.station_id).toBe("bt-pc");
    expect(body.printer_name).toBe("Labels");
    expect(body.html_pages).toBeUndefined();
  });
});
