/** @OnlyCurrentDoc */
const RNP_STORE_SHEET = 'РНП по кабинету';
const RNP_SKU_SHEET = 'РНП по SKU';
const RNP_CLUSTER_SHEET = 'РНП по склейке';
const EXTERNAL_ADS_SELF_BUYOUTS_SHEET = 'Внешняя реклама и самовыкупы';
const OPERATIONS_SHEET = 'Операции';
const MY_PRODUCTS_SHEET = 'Мои товары';
const PLANNING_SHEET = 'Планирование';
const PLAN_FACT_SHEET = 'План/Факт';
const SERVICE_CONFIG_SHEET = '__service_config';
const DATE_SHEET = 'Дата';
const API_CONFIG_CACHE_KEY = 'sheets_api_config_v1';
const API_CONFIG_CACHE_TTL_SECONDS = 21600;
const ENABLE_SERVICE_TIMINGS = false;

const STORE_MANUAL_ROW = 8;
const STORE_DATE_ROW = 2;
const STORE_DATE_START_COL = 6; // F
const STORE_START_SELECTOR_CELL = 'B3';
const STORE_FIELD_KEY = 'store_artificial_orders_qty';
const STORE_ENTITY_KEY = '__store__';

const DATE_SELECTOR_ROW = 2;
const DATE_SELECTOR_COL = 2; // B
const RU_MONTH_NAMES = ['январь','февраль','март','апрель','май','июнь',
  'июль','август','сентябрь','октябрь','ноябрь','декабрь'];

const SKU_SELECTOR_CELL = 'B1';
const SKU_DATE_ROW = 4;
const SKU_STATUS_RANGE = 'B3:D4';
const SKU_STATUS_LOADING_VALUE = 'Загрузка...';
const SKU_STATUS_READY_FORMULA = '=IF($B$1="";"Выберите артикул в ячейке выше";IFERROR(INDEX(\'Мои товары\'!$D:$D;MATCH($B$1;\'Мои товары\'!$M:$M;0));""))';

const CLUSTER_SELECTOR_CELL = 'A1';
const CLUSTER_DATE_ROW = 4;
const CLUSTER_NOTE_FIELD_KEY = 'cluster_note';
const TECH_SHEET = '_Технический';
const CLUSTER_SELECTOR_MERGED_RANGE = 'A1:B2';
const CLUSTER_SELECTOR_VALIDATION_RANGE = 'A1';
const CLUSTER_STATUS_CELL = 'A3';
const CLUSTER_STATUS_LOADING_VALUE = 'Загрузка...';
const TECH_CLUSTER_LIST_RANGE = 'A4:A500';

const MY_PRODUCTS_FIRST_DATA_ROW = 4;
const MY_PRODUCTS_GROUP_START_COL = 5; // E
const MY_PRODUCTS_GROUP_END_COL = 7; // G
const MY_PRODUCTS_CURRENT_COST_COL = 15; // O
const MY_PRODUCTS_ACTIVE_COL = 16; // P
const MY_PRODUCTS_COST_INPUT_COL = 17; // Q
const MY_PRODUCTS_DATE_INPUT_COL = 18; // R
const MY_PRODUCTS_HISTORY_START_COL = 19; // S
const MY_PRODUCTS_MIN_HISTORY_END_COL = 20; // T
const MY_PRODUCTS_HISTORY_GROUP_START_COL = 17; // Q
const MY_PRODUCTS_HELPER_HEADER = 'Для выбора';
const MY_PRODUCTS_HELPER_MIN_COL = 51; // AY
const PRODUCT_COST_FIELD_KEY = 'cost';

const EXTERNAL_MANUAL_FIRST_DATA_ROW = 5;
const EXTERNAL_MANUAL_LAST_COL = 13; // M
const EXTERNAL_MANUAL_SEPARATOR_COL = 10; // J
const EXTERNAL_MANUAL_ENTITY = 'external_ads_self_buyouts';
const EXTERNAL_MANUAL_ENTITY_KEY = '__rows__';
const EXTERNAL_MANUAL_DATE = '1970-01-01';

const OPERATIONS_FIRST_DATA_ROW = 2;
const OPERATIONS_FIRST_DATA_COL = 2; // B
const OPERATIONS_LAST_DATA_COL = 27; // AA
const OPERATIONS_ENTITY = 'operations_sheet';
const OPERATIONS_ENTITY_KEY = '__rows__';
const OPERATIONS_MANUAL_DATE = '1970-01-01';

const DDS_FIRST_DATA_ROW = 1;
const DDS_FIRST_DATA_COL = 1; // A
const DDS_LAST_DATA_COL = 18; // R
const DDS_ENTITY = 'dds_sheet';
const DDS_ENTITY_KEY = '__rows__';
const DDS_MANUAL_DATE = '1970-01-01';

const PLANNING_SELECTOR_RANGE = 'AO1:AQ3';
const PLANNING_FIRST_DATA_ROW = 7;
const PLANNING_PLAN_COL = 9; // I
const PLANNING_DAY_START_COL = 10; // J
const PLANNING_DAY_COUNT = 31; // J:AN
const PLANNING_AVG_CHECK_COL = 41; // AO
const PLANNING_COST_COL = 42; // AP
const PLANNING_BUYOUT_PCT_COL = 43; // AQ
const PLANNING_DRR_PCT_COL = 44; // AR
const PLANNING_INTERNAL_ADS_COL = 45; // AS
const PLANNING_EXTERNAL_ADS_COL = 46; // AT
const PLANNING_EXPENSE_LABEL_COL = 56; // BD
const PLANNING_EXPENSE_VALUE_COL = 58; // BF
const PLANNING_SETTINGS_ENTITY = 'planning';
const PLANNING_SETTINGS_KEY = '__settings__';
const PLANNING_VARIANT_ENTITY = 'planning_variant';
const PLANNING_EXPENSE_ENTITY = 'planning_expense';
const PLANNING_DRR_MODE_FIELD = 'drr_mode';

const MANUAL_SKU_FIELDS = [
  'Остаток на своем складе/ФФ',
  'Затраты на внешний маркетинг',
  'Персональный AI',
];

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('Prime seller')
    .addItem('Включить таблицу', 'installWorkbookTriggers')
    .addToUi();
  loadManualInputsFromStorage();
  const productsSheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(MY_PRODUCTS_SHEET);
  if (productsSheet) refreshMyProductsCostHistoryVisibility_(productsSheet);
  refreshClusterSelectorValidation_();
  restoreSkuStatusFormula_();
}

function installWorkbookTriggers() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const triggers = ScriptApp.getProjectTriggers();
  triggers.forEach((trigger) => {
    if (trigger.getHandlerFunction() === 'onEdit' || trigger.getHandlerFunction() === 'onEditInstallable') {
      ScriptApp.deleteTrigger(trigger);
    }
  });
  ScriptApp.newTrigger('onEditInstallable').forSpreadsheet(ss).onEdit().create();
  try {
    notifyAppsScriptConfigured_();
  } catch (error) {
    PropertiesService.getScriptProperties().setProperty(
      '_last_apps_script_config_error',
      String(error && error.message ? error.message : error) + ' | ' + new Date().toISOString()
    );
  }
  SpreadsheetApp.getUi().alert(
    'Таблица включена. Для полного функционала заполните:\n' +
    '• на листе «Мои товары» — историю себестоимостей и склейки\n' +
    '• на листе «Внешняя реклама и самовыкупы» — ваши ручные данные\n' +
    '• на листе «Планирование» — плановые значения'
  );
}

function testWorkerApiConnection() {
  const config = getApiConfig_();
  if (!config) {
    SpreadsheetApp.getUi().alert(
      'Не найден конфиг сервера. Проверьте лист __service_config или Script Properties: SHEETS_API_BASE_URL и SHEETS_API_KEY.'
    );
    return;
  }

  const response = UrlFetchApp.fetch(config.baseUrl + '/health', {
    method: 'get',
    muteHttpExceptions: true,
  });
  const code = response.getResponseCode();
  const text = response.getContentText();
  if (code >= 200 && code < 300) {
    SpreadsheetApp.getUi().alert('Сервер доступен: ' + text);
    return;
  }

  SpreadsheetApp.getUi().alert('Сервер ответил ошибкой (' + code + '): ' + text);
}

function notifyAppsScriptConfigured_() {
  const config = getApiConfig_();
  if (!config) return false;

  postJsonApi_('/api/v1/sheets/configure-apps-script', {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
  });
  return true;
}

function onEditInstallable(e) {
  if (!e || !e.range) return;

  const sheet = e.range.getSheet();
  const sheetName = sheet.getName();

  // DEBUG: log to Script Properties what onEdit sees
  try {
    PropertiesService.getScriptProperties().setProperty('_last_onEdit',
      JSON.stringify({sheet: sheetName, a1: e.range.getA1Notation(), row: e.range.getRow(), col: e.range.getColumn(), ts: new Date().toISOString()})
    );
  } catch(ex) {}

  if (sheetName === DATE_SHEET) {
    syncGlobalDateEdit_(e);
    return;
  }

  if (sheetName === MY_PRODUCTS_SHEET) {
    if (syncMyProductsCostEdit_(e)) return;
    if (syncMyProductsClusterEdit_(e)) return;
  }

  if (sheetName === EXTERNAL_ADS_SELF_BUYOUTS_SHEET) {
    syncExternalAdsSelfBuyoutsEdit_(e);
    return;
  }

  if (sheetName === OPERATIONS_SHEET) {
    syncOperationsSheetEdit_(e);
    return;
  }

  if (sheetName === PLANNING_SHEET) {
    if (syncPlanningDrrModeEdit_(e)) {
      return;
    }
    if (syncPlanningPlanEdit_(e)) {
      refreshPlanFactFromApi_();
      refreshClusterSheetFromApi_();
      return;
    }
    if (syncPlanningDailyPlanEdit_(e)) {
      refreshPlanFactFromApi_();
      refreshClusterSheetFromApi_();
      return;
    }
    if (syncPlanningManualMetricEdit_(e)) {
      refreshClusterSheetFromApi_();
      return;
    }
    if (syncPlanningExpenseEdit_(e)) return;
    syncPlanningSelectorEdit_(e);
    return;
  }

  if (sheetName === PLAN_FACT_SHEET) {
    syncPlanFactSelectorEdit_(e);
    return;
  }

  if (sheetName === RNP_STORE_SHEET) {
    if (e.range.getA1Notation() === STORE_START_SELECTOR_CELL) {
      refreshRnpStoreFromApi_();
      return;
    }
    syncCabinetManualEdit_(e);
    return;
  }

  if (sheetName === RNP_SKU_SHEET) {
    // SKU selector: B1 (may be merged B1:D2)
    if (e.range.getRow() <= 2 && e.range.getColumn() >= 2 && e.range.getColumn() <= 4) {
      const skuValue = String(sheet.getRange(SKU_SELECTOR_CELL).getDisplayValue() || '').trim();
      if (!skuValue) {
        restoreSkuStatusFormula_();
        return;
      }
      setSkuStatusLoading_();
      const startedAt = Date.now();
      const refreshMs = refreshSkuSheetFromApi_();
      if (ENABLE_SERVICE_TIMINGS) {
        rememberServiceTimings_({
          LAST_RNP_SKU_ON_EDIT_MS: Date.now() - startedAt,
          LAST_RNP_SKU_REFRESH_MS: refreshMs,
          LAST_RNP_SKU_MANUAL_MS: 0,
        });
      }
      return;
    }
    syncSkuManualEdit_(e);
    return;
  }

  if (sheetName === RNP_CLUSTER_SHEET) {
    // Cluster selector: A1 (may be merged A1:B2)
    var row = e.range.getRow();
    var col = e.range.getColumn();
    if (row <= 2 && col <= 2) {
      try {
        setClusterStatusLoading_();
        refreshClusterSheetFromApi_();
      } catch (err) {
        // Log error for debugging
        PropertiesService.getScriptProperties().setProperty('_last_cluster_error', err.message + ' | ' + new Date().toISOString());
      }
      return;
    }
  }
}

function syncGlobalDateEdit_(e) {
  // Trigger on B3:C3 (month/year selector)
  if (!rangeIntersects_(e.range, 3, 2, 3, 3)) return;

  // Skip if this is a programmatic revert (check script property flag)
  var props = PropertiesService.getScriptProperties();
  if (props.getProperty('_date_reverting') === 'true') {
    props.deleteProperty('_date_reverting');
    return;
  }

  // Validate: selected month/year must not be before B2's month/year
  var sheet = e.range.getSheet();
  var b2Value = sheet.getRange('B2').getValue();
  if (b2Value instanceof Date) {
    var baseMonth = b2Value.getMonth(); // 0-based
    var baseYear = b2Value.getFullYear();

    var monthNames = ['январь','февраль','март','апрель','май','июнь',
                      'июль','август','сентябрь','октябрь','ноябрь','декабрь'];
    var selectedMonthStr = String(sheet.getRange('B3').getValue()).trim().toLowerCase();
    var selectedYear = Number(sheet.getRange('C3').getValue());
    var selectedMonth = monthNames.indexOf(selectedMonthStr); // 0-based, -1 if not found

    if (selectedMonth >= 0 && selectedYear > 0) {
      var selectedTotal = selectedYear * 12 + selectedMonth;
      var baseTotal = baseYear * 12 + baseMonth;
      if (selectedTotal < baseTotal) {
        // Set flag to prevent re-trigger on revert
        props.setProperty('_date_reverting', 'true');
        var baseMonthName = monthNames[baseMonth].charAt(0).toUpperCase() + monthNames[baseMonth].slice(1);
        SpreadsheetApp.getUi().alert(
          'Нельзя выбрать дату раньше чем ' + baseMonthName + ' ' + baseYear
        );
        sheet.getRange('B3').setValue(baseMonthName);
        sheet.getRange('C3').setValue(String(baseYear));
        return;
      }
      // Check if selected month is in the future (no data yet)
      var now = new Date();
      var currentTotal = now.getFullYear() * 12 + now.getMonth();
      if (selectedTotal > currentTotal) {
        props.setProperty('_date_reverting', 'true');
        var currentMonthName = monthNames[now.getMonth()].charAt(0).toUpperCase() + monthNames[now.getMonth()].slice(1);
        SpreadsheetApp.getUi().alert(
          'Данных за этот период ещё нет. Максимум: ' + currentMonthName + ' ' + now.getFullYear()
        );
        sheet.getRange('B3').setValue(currentMonthName);
        sheet.getRange('C3').setValue(String(now.getFullYear()));
        return;
      }
    } else {
      // Month or year not fully selected yet — don't validate, don't refresh
      return;
    }
  }

  refreshDateDependentFromApi_();
}

function rangeIntersects_(range, startRow, startCol, endRow, endCol) {
  return range.getRow() <= endRow &&
    range.getLastRow() >= startRow &&
    range.getColumn() <= endCol &&
    range.getLastColumn() >= startCol;
}

function getAnalyticsBaseDate_() {
  const dateSheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(DATE_SHEET);
  if (!dateSheet) return null;
  return normalizeDateValue_(dateSheet.getRange('B2').getValue());
}

function normalizeDateValue_(value) {
  if (!(value instanceof Date) || Number.isNaN(value.getTime())) return null;
  return new Date(value.getFullYear(), value.getMonth(), value.getDate());
}

function monthIndexFromName_(value) {
  return RU_MONTH_NAMES.indexOf(String(value || '').trim().toLowerCase());
}

function monthNameCapitalized_(monthIndex) {
  if (monthIndex < 0 || monthIndex >= RU_MONTH_NAMES.length) return '';
  const monthName = RU_MONTH_NAMES[monthIndex];
  return monthName.charAt(0).toUpperCase() + monthName.slice(1);
}

function formatDateForAlert_(value) {
  return Utilities.formatDate(value, Session.getScriptTimeZone(), 'dd.MM.yyyy');
}

function getEarliestSelectableAnalyticsMonth_(baseDate) {
  const normalized = normalizeDateValue_(baseDate);
  if (!normalized) return null;
  if (normalized.getDate() === 1) {
    return new Date(normalized.getFullYear(), normalized.getMonth(), 1);
  }
  return new Date(normalized.getFullYear(), normalized.getMonth() + 1, 1);
}

function buildAnalyticsMonthRestrictionMessage_(baseDate) {
  const normalized = normalizeDateValue_(baseDate);
  if (!normalized) {
    return 'Нельзя выбрать дату раньше чем началась аналитика.';
  }

  const startedAt = formatDateForAlert_(normalized);
  const earliestMonth = getEarliestSelectableAnalyticsMonth_(normalized);
  if (!earliestMonth) {
    return 'Нельзя выбрать дату раньше чем началась аналитика: ' + startedAt;
  }

  if (normalized.getDate() === 1) {
    return 'Нельзя выбрать дату раньше чем началась аналитика: ' + startedAt;
  }

  return (
    'Нельзя выбрать дату раньше чем началась аналитика: ' + startedAt +
    '. Первый доступный полный месяц: ' +
    monthNameCapitalized_(earliestMonth.getMonth()) + ' ' + earliestMonth.getFullYear()
  );
}

function parsePlanningSelectorDate_(sheet) {
  const year = Number(sheet.getRange('AO2').getValue());
  const monthIndex = monthIndexFromName_(sheet.getRange('AP2').getDisplayValue());
  if (!year || monthIndex < 0) return null;
  return new Date(year, monthIndex, 1);
}

function parsePlanFactSelectorDate_(sheet) {
  const year = Number(sheet.getRange('B2').getValue());
  const monthIndex = monthIndexFromName_(sheet.getRange('C2').getDisplayValue());
  if (!year || monthIndex < 0) return null;
  return new Date(year, monthIndex, 1);
}

function syncMyProductsCostEdit_(e) {
  const range = e.range;
  const sheet = range.getSheet();
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();
  const historyEndCol = getMyProductsHistoryEndCol_(sheet);
  const touchesInputCols = firstCol <= MY_PRODUCTS_DATE_INPUT_COL && lastCol >= MY_PRODUCTS_COST_INPUT_COL;
  const touchesHistoryCols = firstCol <= historyEndCol && lastCol >= MY_PRODUCTS_HISTORY_START_COL;

  if (lastRow < MY_PRODUCTS_FIRST_DATA_ROW) return false;
  if (!touchesInputCols && !touchesHistoryCols) return false;

  let handled = false;
  for (let row = Math.max(firstRow, MY_PRODUCTS_FIRST_DATA_ROW); row <= lastRow; row += 1) {
    if (touchesInputCols) {
      const rowHandled = processMyProductsCostRow_(sheet, row);
      handled = rowHandled || handled;
      if (rowHandled) {
        handled = syncMyProductsHistoryRowToApi_(sheet, row) || handled;
        continue;
      }
    }
    if (touchesHistoryCols) {
      handled = syncMyProductsHistoryRowToApi_(sheet, row) || handled;
    }
  }
  return handled;
}

function syncMyProductsClusterEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();

  if (lastRow < MY_PRODUCTS_FIRST_DATA_ROW) return false;

  const touchesGroupCols = firstCol <= MY_PRODUCTS_GROUP_END_COL && lastCol >= MY_PRODUCTS_GROUP_START_COL;
  const touchesActiveCol = firstCol <= MY_PRODUCTS_ACTIVE_COL && lastCol >= MY_PRODUCTS_ACTIVE_COL;
  if (!touchesGroupCols && !touchesActiveCol) return false;

  SpreadsheetApp.flush();
  refreshClusterSelectorValidation_();
  refreshClusterSheetFromApi_();
  return true;
}

function refreshClusterSelectorValidation_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const clusterSheet = ss.getSheetByName(RNP_CLUSTER_SHEET);
  const techSheet = ss.getSheetByName(TECH_SHEET);
  if (!clusterSheet) return;
  clusterSheet.getRange(CLUSTER_SELECTOR_MERGED_RANGE).clearDataValidations();
  const targetRange = clusterSheet.getRange(CLUSTER_SELECTOR_VALIDATION_RANGE);
  if (!techSheet) {
    return;
  }

  const sourceRange = techSheet.getRange(TECH_CLUSTER_LIST_RANGE);
  const rule = SpreadsheetApp.newDataValidation()
    .requireValueInRange(sourceRange, true)
    .setAllowInvalid(true)
    .build();
  targetRange.setDataValidation(rule);
}

function getActiveClusterOptions_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const productsSheet = ss.getSheetByName(MY_PRODUCTS_SHEET);
  if (!productsSheet) return [];

  const lastRow = productsSheet.getLastRow();
  if (lastRow < MY_PRODUCTS_FIRST_DATA_ROW) return [];

  const rowCount = lastRow - MY_PRODUCTS_FIRST_DATA_ROW + 1;
  const values = productsSheet
    .getRange(MY_PRODUCTS_FIRST_DATA_ROW, MY_PRODUCTS_GROUP_START_COL, rowCount, MY_PRODUCTS_ACTIVE_COL - MY_PRODUCTS_GROUP_START_COL + 1)
    .getDisplayValues();

  const result = [];
  const seen = {};
  values.forEach((row) => {
    const activeRaw = row[MY_PRODUCTS_ACTIVE_COL - MY_PRODUCTS_GROUP_START_COL];
    const active = normalizeClusterActiveFlag_(activeRaw);
    if (!active) return;

    for (let idx = 0; idx < 3; idx += 1) {
      const value = String(row[idx] || '').trim();
      if (!value || seen[value]) continue;
      seen[value] = true;
      result.push(value);
    }
  });

  return result;
}

function normalizeClusterActiveFlag_(value) {
  const normalized = String(value || '').trim().toLowerCase();
  if (!normalized) return true;
  return normalized !== 'false' &&
    normalized !== '0' &&
    normalized !== 'нет' &&
    normalized !== 'no';
}

function processMyProductsCostRow_(sheet, row) {
  const inputRange = sheet.getRange(row, MY_PRODUCTS_COST_INPUT_COL, 1, 2);
  const inputValues = inputRange.getValues()[0];
  const cost = inputValues[0];
  const costDate = inputValues[1];
  if (cost === '' || costDate === '') return false;

  const historyEndCol = getMyProductsHistoryEndCol_(sheet);
  const historyWidth = historyEndCol - MY_PRODUCTS_HISTORY_START_COL + 1;
  const historyRange = sheet.getRange(row, MY_PRODUCTS_HISTORY_START_COL, 1, historyWidth);
  const historyValues = historyRange.getValues()[0];
  const costDateKey = toDateKey_(costDate);
  if (!costDateKey) {
    setMyProductsCostInputError_(sheet, row, 'Введите корректную дату себестоимости.');
    return true;
  }

  const latestHistoryDateKey = getMyProductsLatestHistoryDateKey_(historyValues);
  if (latestHistoryDateKey && costDateKey <= latestHistoryDateKey) {
    setMyProductsCostInputError_(
      sheet,
      row,
      'Дата новой себестоимости не может быть раньше или совпадать с последней сохранённой датой: ' +
        formatDateKeyRu_(latestHistoryDateKey)
    );
    return true;
  }

  clearMyProductsCostInputError_(sheet, row);
  ensureMyProductsHistoryCapacity_(sheet, row);
  const nextHistoryEndCol = getMyProductsHistoryEndCol_(sheet);
  const nextHistoryWidth = nextHistoryEndCol - MY_PRODUCTS_HISTORY_START_COL + 1;
  const nextHistoryRange = sheet.getRange(row, MY_PRODUCTS_HISTORY_START_COL, 1, nextHistoryWidth);
  const nextHistoryValues = nextHistoryRange.getValues()[0];
  const compactHistory = compactCostHistoryPairs_(nextHistoryValues);
  const nextHistory = [cost, costDate].concat(compactHistory).slice(0, nextHistoryWidth);
  nextHistoryRange.setValues([nextHistory]);
  inputRange.clearContent();

  sheet.getRange(row, MY_PRODUCTS_CURRENT_COST_COL).setFormula(myProductsCurrentCostFormula_(row));
  refreshMyProductsCostHistoryVisibility_(sheet);

  const entityKey = getMyProductsVariantKey_(sheet, row);
  if (entityKey) {
    saveManualValueToApi_('product_variant', entityKey, PRODUCT_COST_FIELD_KEY, costDate, cost);
  }
  return true;
}

function compactCostHistoryPairs_(values) {
  const result = [];
  for (let idx = 0; idx < values.length; idx += 2) {
    const cost = values[idx];
    const costDate = values[idx + 1];
    if (cost === '' || cost === null || costDate === '' || costDate === null) continue;
    result.push(cost, costDate);
  }
  while (result.length < values.length) result.push('');
  return result.slice(0, values.length);
}

function getMyProductsLatestHistoryDateKey_(values) {
  let latest = '';
  for (let idx = 1; idx < values.length; idx += 2) {
    const dateKey = toDateKey_(values[idx]);
    if (dateKey && (!latest || dateKey > latest)) latest = dateKey;
  }
  return latest;
}

function formatDateKeyRu_(dateKey) {
  if (!dateKey) return '';
  const parts = String(dateKey).split('-');
  if (parts.length !== 3) return String(dateKey);
  return parts[2] + '.' + parts[1] + '.' + parts[0];
}

function setMyProductsCostInputError_(sheet, row, message) {
  sheet.getRange(row, MY_PRODUCTS_DATE_INPUT_COL).setNote(message);
  SpreadsheetApp.getActiveSpreadsheet().toast(message, 'Мои товары', 5);
}

function clearMyProductsCostInputError_(sheet, row) {
  sheet.getRange(row, MY_PRODUCTS_DATE_INPUT_COL).clearNote();
}

function setMyProductsHistoryError_(sheet, row, col, message) {
  sheet.getRange(row, col).setNote(message);
  SpreadsheetApp.getActiveSpreadsheet().toast(message, 'Мои товары', 5);
}

function clearMyProductsHistoryErrors_(sheet, row) {
  const historyEndCol = getMyProductsHistoryEndCol_(sheet);
  if (historyEndCol < MY_PRODUCTS_HISTORY_START_COL) return;
  sheet.getRange(row, MY_PRODUCTS_HISTORY_START_COL, 1, historyEndCol - MY_PRODUCTS_HISTORY_START_COL + 1).clearNote();
}

function parseMyProductsHistoryCost_(value) {
  if (typeof value === 'number') return value;
  if (value === '' || value === null) return NaN;
  return Number(String(value).replace(',', '.').replace(/\s+/g, ''));
}

function collectMyProductsHistoryPayload_(sheet, row) {
  const nmId = getMyProductsNmId_(sheet, row);
  if (!nmId) return { skip: true, entries: [] };

  const historyEndCol = getMyProductsHistoryEndCol_(sheet);
  const historyWidth = historyEndCol - MY_PRODUCTS_HISTORY_START_COL + 1;
  if (historyWidth <= 0) return { nmId: nmId, entries: [] };

  const historyValues = sheet.getRange(row, MY_PRODUCTS_HISTORY_START_COL, 1, historyWidth).getValues()[0];
  const seenDateKeys = {};
  const entries = [];
  for (let idx = 0; idx < historyValues.length; idx += 2) {
    const cost = historyValues[idx];
    const costDate = historyValues[idx + 1];
    const costCol = MY_PRODUCTS_HISTORY_START_COL + idx;
    const dateCol = costCol + 1;
    const costBlank = cost === '' || cost === null;
    const dateBlank = costDate === '' || costDate === null;

    if (costBlank && dateBlank) continue;
    if (costBlank || dateBlank) {
      return {
        nmId: nmId,
        error: 'В истории себестоимости каждая запись должна содержать и цену, и дату.',
        errorCol: dateBlank ? dateCol : costCol,
      };
    }

    const costNum = parseMyProductsHistoryCost_(cost);
    if (!isFinite(costNum) || costNum < 0) {
      return {
        nmId: nmId,
        error: 'Введите корректную неотрицательную себестоимость.',
        errorCol: costCol,
      };
    }

    const dateKey = toDateKey_(costDate);
    if (!dateKey) {
      return {
        nmId: nmId,
        error: 'Введите корректную дату себестоимости.',
        errorCol: dateCol,
      };
    }
    if (seenDateKeys[dateKey]) {
      return {
        nmId: nmId,
        error: 'В истории себестоимости не может быть двух записей на одну и ту же дату: ' + formatDateKeyRu_(dateKey),
        errorCol: dateCol,
      };
    }
    seenDateKeys[dateKey] = true;
    entries.push({
      nm_id: nmId,
      effective_date: dateKey,
      cost: costNum,
    });
  }

  return {
    nmId: nmId,
    entries: entries,
  };
}

function getMyProductsNmId_(sheet, row) {
  const nmIdRaw = sheet.getRange(row, 8).getDisplayValue();
  const nmId = parseInt(String(nmIdRaw).replace(/\s+/g, ''), 10);
  if (!nmId || Number.isNaN(nmId) || nmId <= 0) return 0;
  return nmId;
}

function syncMyProductsHistoryRowToApi_(sheet, row) {
  const config = getApiConfig_();
  if (!config) return false;

  const payload = collectMyProductsHistoryPayload_(sheet, row);
  if (payload.skip) return false;
  if (payload.error) {
    clearMyProductsHistoryErrors_(sheet, row);
    setMyProductsHistoryError_(sheet, row, payload.errorCol || MY_PRODUCTS_DATE_INPUT_COL, payload.error);
    return true;
  }

  clearMyProductsHistoryErrors_(sheet, row);
  try {
    postJsonApi_('/api/v1/sheets/save-cost-history', {
      spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
      replace_per_nm: true,
      replace_nm_id: payload.nmId,
      entries: payload.entries || [],
    });
    return true;
  } catch (err) {
    PropertiesService.getScriptProperties().setProperty(
      '_last_cost_history_error',
      err.message + ' nm=' + payload.nmId + ' | ' + new Date().toISOString()
    );
    return false;
  }
}

function ensureMyProductsHistoryCapacity_(sheet, row) {
  const historyEndCol = getMyProductsHistoryEndCol_(sheet);
  const historyWidth = historyEndCol - MY_PRODUCTS_HISTORY_START_COL + 1;
  if (historyWidth < 2) return;

  const historyValues = sheet
    .getRange(row, MY_PRODUCTS_HISTORY_START_COL, 1, historyWidth)
    .getValues()[0];
  const compactHistory = compactCostHistoryPairs_(historyValues);
  const filledWidth = compactHistory.filter(function(value) {
    return value !== '' && value !== null;
  }).length;

  // We need two free cells for the previous newest pair after Q:R becomes S:T.
  if (filledWidth <= historyWidth - 2) return;

  const helperCol = getMyProductsHelperCol_(sheet);
  sheet.insertColumnsBefore(helperCol, 2);
  const newHistoryStartCol = helperCol;
  const formatSourceCol = Math.max(MY_PRODUCTS_HISTORY_START_COL, helperCol - 2);
  sheet
    .getRange(1, formatSourceCol, Math.max(sheet.getMaxRows(), 3), 2)
    .copyTo(sheet.getRange(1, newHistoryStartCol, Math.max(sheet.getMaxRows(), 3), 2), { formatOnly: true });
  sheet.getRange(3, newHistoryStartCol, 1, 2).setValues([['Себестоимость', 'Дата']]);
  sheet.getRange(MY_PRODUCTS_FIRST_DATA_ROW, newHistoryStartCol + 1, Math.max(sheet.getLastRow() - MY_PRODUCTS_FIRST_DATA_ROW + 1, 1), 1)
    .setNumberFormat('dd.mm.yyyy');
}

function getMyProductsHelperCol_(sheet) {
  const historyEndCol = getMyProductsHistoryEndCol_(sheet);
  return Math.max(MY_PRODUCTS_HELPER_MIN_COL, historyEndCol + 1);
}

function getMyProductsHistoryEndCol_(sheet) {
  const lastCol = Math.max(sheet.getLastColumn(), MY_PRODUCTS_MIN_HISTORY_END_COL);
  const headers = sheet.getRange(3, MY_PRODUCTS_COST_INPUT_COL, 1, lastCol - MY_PRODUCTS_COST_INPUT_COL + 1).getDisplayValues()[0];
  let historyEndCol = MY_PRODUCTS_MIN_HISTORY_END_COL;
  for (let offset = 2; offset + 1 < headers.length; offset += 2) {
    const costHeader = String(headers[offset] || '').trim();
    const dateHeader = String(headers[offset + 1] || '').trim();
    if (costHeader !== 'Себестоимость' || dateHeader !== 'Дата') break;
    historyEndCol = MY_PRODUCTS_COST_INPUT_COL + offset + 1;
  }
  return historyEndCol;
}

function getMyProductsVariantKey_(sheet, row) {
  const barcode = String(sheet.getRange(row, 2).getDisplayValue()).trim();
  const nmId = String(sheet.getRange(row, 8).getDisplayValue()).trim();
  const vendor = String(sheet.getRange(row, 13).getDisplayValue()).trim();
  const size = String(sheet.getRange(row, 14).getDisplayValue()).trim();
  if (!nmId) return '';
  if (barcode) return nmId + '|barcode:' + barcode;
  return nmId + '|vendor:' + vendor + '|size:' + size;
}

function myProductsCurrentCostFormula_(row) {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(MY_PRODUCTS_SHEET);
  const historyEndCol = sheet ? getMyProductsHistoryEndCol_(sheet) : MY_PRODUCTS_MIN_HISTORY_END_COL;
  const cells = ['Q' + row];
  for (let col = MY_PRODUCTS_HISTORY_START_COL; col <= historyEndCol; col += 2) {
    cells.push(columnLetter_(col) + row);
  }
  const arrayExpr = '{' + cells.join(';') + '}';
  return '=IFERROR(INDEX(FILTER(' + arrayExpr + ';' + arrayExpr + '<>"");1);"")';
}

function refreshMyProductsCostHistoryVisibility_(sheet) {
  const historyEndCol = getMyProductsHistoryEndCol_(sheet);
  if (historyEndCol >= MY_PRODUCTS_COST_INPUT_COL) {
    sheet.showColumns(MY_PRODUCTS_COST_INPUT_COL, historyEndCol - MY_PRODUCTS_COST_INPUT_COL + 1);
  }
  for (let col = MY_PRODUCTS_DATE_INPUT_COL; col <= historyEndCol; col += 2) {
    sheet
      .getRange(MY_PRODUCTS_FIRST_DATA_ROW, col, Math.max(sheet.getLastRow() - MY_PRODUCTS_FIRST_DATA_ROW + 1, 1), 1)
      .setNumberFormat('dd.mm.yyyy');
  }
  applyMyProductsActiveCheckboxValidation_(sheet);
  applyMyProductsDateInputValidation_(sheet);
}

function applyMyProductsActiveCheckboxValidation_(sheet) {
  if (!sheet) return;
  const rowCount = Math.max(sheet.getMaxRows() - MY_PRODUCTS_FIRST_DATA_ROW + 1, 1);
  const rule = SpreadsheetApp.newDataValidation()
    .requireCheckbox()
    .setAllowInvalid(false)
    .build();
  sheet
    .getRange(MY_PRODUCTS_FIRST_DATA_ROW, MY_PRODUCTS_ACTIVE_COL, rowCount, 1)
    .setDataValidation(rule);
}

function applyMyProductsDateInputValidation_(sheet) {
  if (!sheet) return;
  const rowCount = Math.max(sheet.getMaxRows() - MY_PRODUCTS_FIRST_DATA_ROW + 1, 1);
  const rule = SpreadsheetApp.newDataValidation()
    .requireDate()
    .setAllowInvalid(false)
    .build();
  sheet
    .getRange(MY_PRODUCTS_FIRST_DATA_ROW, MY_PRODUCTS_DATE_INPUT_COL, rowCount, 1)
    .setDataValidation(rule)
    .setNumberFormat('dd.mm.yyyy');
}

function columnLetter_(col) {
  let result = '';
  let current = col;
  while (current > 0) {
    const mod = (current - 1) % 26;
    result = String.fromCharCode(65 + mod) + result;
    current = Math.floor((current - mod) / 26);
  }
  return result;
}

function loadManualInputsFromStorage() {
  loadSkuManualInputs_();
  loadClusterNotes_();
}

function syncExternalAdsSelfBuyoutsEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();

  if (lastRow < EXTERNAL_MANUAL_FIRST_DATA_ROW) return;
  if (firstCol > EXTERNAL_MANUAL_LAST_COL || lastCol < 1) return;
  if (firstCol === EXTERNAL_MANUAL_SEPARATOR_COL && lastCol === EXTERNAL_MANUAL_SEPARATOR_COL) return;

  const sheet = range.getSheet();
  for (let row = Math.max(firstRow, EXTERNAL_MANUAL_FIRST_DATA_ROW); row <= lastRow; row += 1) {
    saveExternalAdsSelfBuyoutsRow_(sheet, row);
  }
}

function saveExternalAdsSelfBuyoutsRow_(sheet, row) {
  const leftValues = sheet.getRange(row, 1, 1, 9).getValues()[0];
  const rightValues = sheet.getRange(row, 11, 1, 3).getValues()[0];
  const payload = {
    row: row,
    left: leftValues.map(serializeManualPayloadValue_),
    right: rightValues.map(serializeManualPayloadValue_),
  };

  const value = isExternalAdsSelfBuyoutsPayloadEmpty_(payload) ? '' : payload;
  saveManualValueToApi_(
    EXTERNAL_MANUAL_ENTITY,
    EXTERNAL_MANUAL_ENTITY_KEY,
    'row_' + String(row).padStart(4, '0'),
    EXTERNAL_MANUAL_DATE,
    value
  );
}

function serializeManualPayloadValue_(value) {
  if (value instanceof Date) return toDateKey_(value);
  return value;
}

function isExternalAdsSelfBuyoutsPayloadEmpty_(payload) {
  const values = payload.left.concat(payload.right);
  return values.every((value) => value === '' || value === null || value === false);
}

function syncOperationsSheetEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();

  if (lastRow < OPERATIONS_FIRST_DATA_ROW) return;
  if (firstCol > OPERATIONS_LAST_DATA_COL || lastCol < OPERATIONS_FIRST_DATA_COL) return;

  const sheet = range.getSheet();
  for (let row = Math.max(firstRow, OPERATIONS_FIRST_DATA_ROW); row <= lastRow; row += 1) {
    saveOperationsSheetRow_(sheet, row);
  }
}

function saveOperationsSheetRow_(sheet, row) {
  const rowValues = sheet
    .getRange(row, OPERATIONS_FIRST_DATA_COL, 1, OPERATIONS_LAST_DATA_COL - OPERATIONS_FIRST_DATA_COL + 1)
    .getValues()[0]
    .map(serializeManualPayloadValue_);

  const value = isOperationsSheetRowEmpty_(rowValues) ? '' : rowValues;
  saveManualValueToApi_(
    OPERATIONS_ENTITY,
    OPERATIONS_ENTITY_KEY,
    'row_' + String(row).padStart(4, '0'),
    OPERATIONS_MANUAL_DATE,
    value
  );
}

function isOperationsSheetRowEmpty_(values) {
  return values.every((value) => value === '' || value === null || value === false);
}

function syncPlanningPlanEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();

  if (lastRow < PLANNING_FIRST_DATA_ROW) return false;
  if (firstCol > PLANNING_PLAN_COL || lastCol < PLANNING_PLAN_COL) return false;

  const sheet = range.getSheet();
  const daysInMonth = getPlanningDaysInSelectedMonth_(sheet);
  for (let row = Math.max(firstRow, PLANNING_FIRST_DATA_ROW); row <= lastRow; row += 1) {
    distributePlanningMonthPlan_(sheet, row, daysInMonth);
    savePlanningRowField_(sheet, row, 'month_plan_qty', sheet.getRange(row, PLANNING_PLAN_COL).getValue());
    savePlanningDayFields_(sheet, row, 1, PLANNING_DAY_COUNT);
  }
  return true;
}

function syncPlanningDailyPlanEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();
  const firstDayCol = PLANNING_DAY_START_COL;
  const lastDayCol = PLANNING_DAY_START_COL + PLANNING_DAY_COUNT - 1;

  if (lastRow < PLANNING_FIRST_DATA_ROW) return false;
  if (firstCol > lastDayCol || lastCol < firstDayCol) return false;
  const sheet = range.getSheet();
  for (let row = Math.max(firstRow, PLANNING_FIRST_DATA_ROW); row <= lastRow; row += 1) {
    // При ручной правке любого дня держим I как явную сумму всех дней,
    // а не как формулу, чтобы состояние месяца было полностью DB-backed.
    const monthPlanQty = sumPlanningDayValues_(sheet, row);
    sheet.getRange(row, PLANNING_PLAN_COL).setValue(monthPlanQty);
    // «Замораживаем» полное состояние строки в БД при правке любого дня:
    //   - month_plan_qty = сумма J:AN
    //   - day_01..day_31 — все 31 значение, чтобы дни, которые клиент НЕ
    //     трогал, тоже сохранились как явный ручной ввод и при следующем
    //     refresh (смена месяца / ночное обновление) НЕ пересчитывались
    //     заново по advice_qty / month_plan / days.
    savePlanningRowField_(sheet, row, 'month_plan_qty', monthPlanQty);
    savePlanningDayFields_(sheet, row, 1, PLANNING_DAY_COUNT);
  }
  return true;
}

function syncPlanningDrrModeEdit_(e) {
  const range = e.range;
  if (range.getRow() !== 4) return false;
  const col = range.getColumn();
  if (col !== PLANNING_DRR_PCT_COL && col !== PLANNING_INTERNAL_ADS_COL) return false;

  const sheet = range.getSheet();
  const usePercent = col === PLANNING_DRR_PCT_COL;
  sheet.getRange(4, PLANNING_DRR_PCT_COL).setValue(usePercent);
  sheet.getRange(4, PLANNING_INTERNAL_ADS_COL).setValue(!usePercent);
  saveManualValueToApi_(
    PLANNING_SETTINGS_ENTITY,
    PLANNING_SETTINGS_KEY,
    PLANNING_DRR_MODE_FIELD,
    getPlanningSelectedMonthStart_(sheet),
    usePercent ? 'percent' : 'fixed'
  );
  return true;
}

function syncPlanningManualMetricEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();
  const fieldByCol = {};
  fieldByCol[PLANNING_AVG_CHECK_COL] = 'avg_check';
  fieldByCol[PLANNING_BUYOUT_PCT_COL] = 'buyout_pct';
  fieldByCol[PLANNING_DRR_PCT_COL] = 'drr_pct';
  fieldByCol[PLANNING_INTERNAL_ADS_COL] = 'internal_ads';
  fieldByCol[PLANNING_EXTERNAL_ADS_COL] = 'external_ads';

  if (lastRow < PLANNING_FIRST_DATA_ROW) return false;
  if (firstCol > PLANNING_EXTERNAL_ADS_COL || lastCol < PLANNING_AVG_CHECK_COL) return false;

  const sheet = range.getSheet();
  let handled = false;
  if (firstCol <= PLANNING_COST_COL && lastCol >= PLANNING_COST_COL) {
    restorePlanningCostFormulas_(sheet, Math.max(firstRow, PLANNING_FIRST_DATA_ROW), lastRow);
    handled = true;
  }
  for (let row = Math.max(firstRow, PLANNING_FIRST_DATA_ROW); row <= lastRow; row += 1) {
    for (let col = Math.max(firstCol, PLANNING_AVG_CHECK_COL); col <= Math.min(lastCol, PLANNING_EXTERNAL_ADS_COL); col += 1) {
      const fieldKey = fieldByCol[col];
      if (!fieldKey) continue;
      savePlanningRowField_(sheet, row, fieldKey, sheet.getRange(row, col).getValue());
      handled = true;
    }
  }
  return handled;
}

function restorePlanningCostFormulas_(sheet, firstRow, lastRow) {
  const formulas = [];
  for (let row = firstRow; row <= lastRow; row += 1) {
    formulas.push([planningCostFormula_(row)]);
  }
  sheet.getRange(firstRow, PLANNING_COST_COL, formulas.length, 1).setFormulas(formulas);
}

function planningCostFormula_(row) {
  return '=IFERROR(AVERAGE(FILTER(\'Мои товары\'!$O$4:$O;\'Мои товары\'!$M$4:$M=$C' + row + ';\'Мои товары\'!$O$4:$O<>"";((\'Мои товары\'!$P$4:$P=TRUE)+(\'Мои товары\'!$P$4:$P=""))>0));0)';
}

function syncPlanningExpenseEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();
  if (firstCol > PLANNING_EXPENSE_VALUE_COL || lastCol < PLANNING_EXPENSE_VALUE_COL) return false;

  const sheet = range.getSheet();
  let handled = false;
  for (let row = Math.max(firstRow, PLANNING_FIRST_DATA_ROW); row <= lastRow; row += 1) {
    const label = String(sheet.getRange(row, PLANNING_EXPENSE_LABEL_COL).getDisplayValue()).trim();
    if (!label) continue;
    saveManualValueToApi_(
      PLANNING_EXPENSE_ENTITY,
      label,
      'operation_expense',
      getPlanningSelectedMonthStart_(sheet),
      sheet.getRange(row, PLANNING_EXPENSE_VALUE_COL).getValue()
    );
    handled = true;
  }
  return handled;
}

function savePlanningDayFields_(sheet, row, startDay, endDay) {
  for (let day = startDay; day <= endDay; day += 1) {
    const col = PLANNING_DAY_START_COL + day - 1;
    savePlanningRowField_(sheet, row, 'day_' + String(day).padStart(2, '0'), sheet.getRange(row, col).getValue());
  }
}

function savePlanningRowField_(sheet, row, fieldKey, value) {
  const entityKey = getPlanningVariantKey_(sheet, row);
  if (!entityKey) return false;
  return saveManualValueToApi_(
    PLANNING_VARIANT_ENTITY,
    entityKey,
    fieldKey,
    getPlanningSelectedMonthStart_(sheet),
    value
  );
}

function getPlanningVariantKey_(sheet, row) {
  const imageFormula = String(sheet.getRange(row, 2).getFormula() || '');
  const nmMatch = imageFormula.match(/catalog\/(\d+)\//) || imageFormula.match(/part\d+\/(\d+)\/images/);
  const nmId = nmMatch ? nmMatch[1] : '';
  const vendor = String(sheet.getRange(row, 3).getDisplayValue()).trim();
  const barcode = String(sheet.getRange(row, 4).getDisplayValue()).trim();
  if (!nmId && !vendor) return '';
  if (barcode) return nmId + '|barcode:' + barcode;
  return nmId + '|vendor:' + vendor + '|size:';
}

/**
 * One-shot sync of the entire Планирование sheet to the backend DB.
 *
 * Runs through every product row from PLANNING_FIRST_DATA_ROW to the
 * last row that has a non-empty B-column (image formula) and pushes:
 *   - 'month_plan_qty' (column I) to API
 *   - 'day_01' .. 'day_31' (columns J..AN) to API
 *   - 'avg_check', 'buyout_pct', 'drr_pct', 'internal_ads', 'external_ads'
 *   - expense values from BF for the selected month
 *
 * Use case: after the workbook was opened for the first time,
 * triggers may not have caught individual edits, so the DB is missing
 * planning data. This function reconciles the entire sheet with the
 * DB in one batch.
 */
function syncPlanningSheetToDb() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName(PLANNING_SHEET);
  if (!sheet) {
    SpreadsheetApp.getUi().alert('Лист "' + PLANNING_SHEET + '" не найден.');
    return;
  }
  const config = getApiConfig_();
  if (!config) {
    SpreadsheetApp.getUi().alert(
      'Не найден конфиг сервера. Настройте __service_config или Script Properties.'
    );
    return;
  }

  const lastRow = sheet.getLastRow();
  if (lastRow < PLANNING_FIRST_DATA_ROW) {
    SpreadsheetApp.getUi().alert('Нет данных для синхронизации.');
    return;
  }

  const monthStart = getPlanningSelectedMonthStart_(sheet);
  let pushedRows = 0;
  let skippedRows = 0;
  let pushedFields = 0;

  for (let row = PLANNING_FIRST_DATA_ROW; row <= lastRow; row += 1) {
    const entityKey = getPlanningVariantKey_(sheet, row);
    if (!entityKey) {
      skippedRows += 1;
      continue;
    }

    // 1) month_plan_qty (column I)
    const monthPlanRaw = sheet.getRange(row, PLANNING_PLAN_COL).getValue();
    if (monthPlanRaw !== '' && monthPlanRaw !== null) {
      saveManualValueToApi_(
        PLANNING_VARIANT_ENTITY,
        entityKey,
        'month_plan_qty',
        monthStart,
        monthPlanRaw
      );
      pushedFields += 1;
    }

    // 2) day_01 .. day_31 (columns J..AN)
    for (let day = 1; day <= PLANNING_DAY_COUNT; day += 1) {
      const col = PLANNING_DAY_START_COL + day - 1;
      const dayValue = sheet.getRange(row, col).getValue();
      if (dayValue === '' || dayValue === null) continue;
      const fieldKey = 'day_' + String(day).padStart(2, '0');
      saveManualValueToApi_(
        PLANNING_VARIANT_ENTITY,
        entityKey,
        fieldKey,
        monthStart,
        dayValue
      );
      pushedFields += 1;
    }

    // 3) Per-row metrics (avg_check, buyout_pct, drr_pct, internal_ads, external_ads)
    const fieldByCol = {};
    fieldByCol[PLANNING_AVG_CHECK_COL] = 'avg_check';
    fieldByCol[PLANNING_BUYOUT_PCT_COL] = 'buyout_pct';
    fieldByCol[PLANNING_DRR_PCT_COL] = 'drr_pct';
    fieldByCol[PLANNING_INTERNAL_ADS_COL] = 'internal_ads';
    fieldByCol[PLANNING_EXTERNAL_ADS_COL] = 'external_ads';
    for (const colStr in fieldByCol) {
      const col = Number(colStr);
      const value = sheet.getRange(row, col).getValue();
      if (value === '' || value === null) continue;
      saveManualValueToApi_(
        PLANNING_VARIANT_ENTITY,
        entityKey,
        fieldByCol[col],
        monthStart,
        value
      );
      pushedFields += 1;
    }

    pushedRows += 1;
  }

  for (let offset = 0; offset < 9; offset += 1) {
    const row = PLANNING_FIRST_DATA_ROW + offset;
    const label = String(sheet.getRange(row, PLANNING_EXPENSE_LABEL_COL).getDisplayValue()).trim();
    if (!label) continue;

    saveManualValueToApi_(
      PLANNING_EXPENSE_ENTITY,
      label,
      'operation_expense',
      monthStart,
      sheet.getRange(row, PLANNING_EXPENSE_VALUE_COL).getValue()
    );
    pushedFields += 1;
  }

  SpreadsheetApp.getUi().alert(
    'Готово: синхронизировано ' + pushedRows + ' строк (' + pushedFields +
    ' полей). Пропущено строк без идентификатора: ' + skippedRows + '.'
  );
}

function restorePlanningInternalAdsFormulas_(sheet) {
  const lastRow = Math.max(sheet.getLastRow(), PLANNING_FIRST_DATA_ROW);
  const formulas = [];
  for (let row = PLANNING_FIRST_DATA_ROW; row <= lastRow; row += 1) {
    formulas.push(['=IFERROR(ROUND($AW' + row + '*$AR' + row + ';0);0)']);
  }
  sheet
    .getRange(PLANNING_FIRST_DATA_ROW, PLANNING_INTERNAL_ADS_COL, formulas.length, 1)
    .setFormulas(formulas);
}

function freezePlanningInternalAdsValues_(sheet) {
  const lastRow = Math.max(sheet.getLastRow(), PLANNING_FIRST_DATA_ROW);
  const range = sheet.getRange(PLANNING_FIRST_DATA_ROW, PLANNING_INTERNAL_ADS_COL, lastRow - PLANNING_FIRST_DATA_ROW + 1, 1);
  range.setValues(range.getValues());
  range.setNumberFormat('#,##0" руб"');
}

function distributePlanningMonthPlan_(sheet, row, daysInMonth) {
  const rawPlan = sheet.getRange(row, PLANNING_PLAN_COL).getValue();
  const plan = Math.max(0, Math.round(Number(rawPlan) || 0));
  const activeDays = Math.max(1, Math.min(daysInMonth, PLANNING_DAY_COUNT));
  const baseQty = Math.floor(plan / activeDays);
  const remainder = plan % activeDays;
  const dayValues = [];

  for (let idx = 0; idx < PLANNING_DAY_COUNT; idx += 1) {
    dayValues.push(idx < activeDays ? baseQty + (idx < remainder ? 1 : 0) : '');
  }

  sheet.getRange(row, PLANNING_DAY_START_COL, 1, PLANNING_DAY_COUNT).setValues([dayValues]);
  sheet.getRange(row, PLANNING_PLAN_COL).setValue(plan);
}

function sumPlanningDayValues_(sheet, row) {
  const values = sheet.getRange(row, PLANNING_DAY_START_COL, 1, PLANNING_DAY_COUNT).getValues()[0];
  let total = 0;
  values.forEach((value) => {
    const numeric = Number(value);
    if (!Number.isNaN(numeric) && value !== '' && value !== null) total += numeric;
  });
  return Math.max(0, Math.round(total));
}

function getPlanningDaysInSelectedMonth_(sheet) {
  return new Date(
    getPlanningSelectedYear_(sheet),
    getPlanningSelectedMonthNumber_(sheet),
    0
  ).getDate();
}

function getPlanningSelectedMonthStart_(sheet) {
  return new Date(
    getPlanningSelectedYear_(sheet),
    getPlanningSelectedMonthNumber_(sheet) - 1,
    1
  );
}

function getPlanningSelectedYear_(sheet) {
  return Number(sheet.getRange('AO2').getValue()) || new Date().getFullYear();
}

function getPlanningSelectedMonthNumber_(sheet) {
  const monthValue = String(sheet.getRange('AP2').getDisplayValue() || '').trim().toLowerCase();
  const monthMap = {
    'январь': 1,
    'февраль': 2,
    'март': 3,
    'апрель': 4,
    'май': 5,
    'июнь': 6,
    'июль': 7,
    'август': 8,
    'сентябрь': 9,
    'октябрь': 10,
    'ноябрь': 11,
    'декабрь': 12,
  };
  return monthMap[monthValue] || (new Date().getMonth() + 1);
}

function syncPlanningSelectorEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();
  const intersectsSelector = firstRow <= 3 && lastRow >= 1 && firstCol <= 43 && lastCol >= 41;
  if (!intersectsSelector) return;
  const touchesPlanningDateSelector = rangeIntersects_(range, 2, 41, 2, 42);

  if (touchesPlanningDateSelector) {
    const props = PropertiesService.getScriptProperties();
    if (props.getProperty('_planning_selector_reverting') === 'true') {
      props.deleteProperty('_planning_selector_reverting');
      return;
    }

    const sheet = range.getSheet();
    const baseDate = getAnalyticsBaseDate_();
    const selectedDate = parsePlanningSelectorDate_(sheet);
    if (!selectedDate) return;

    if (baseDate) {
      const earliestMonth = getEarliestSelectableAnalyticsMonth_(baseDate) || baseDate;
      const selectedTotal = selectedDate.getFullYear() * 12 + selectedDate.getMonth();
      const earliestTotal = earliestMonth.getFullYear() * 12 + earliestMonth.getMonth();
      if (selectedTotal < earliestTotal) {
        props.setProperty('_planning_selector_reverting', 'true');
        sheet.getRange('AO2').setValue(String(earliestMonth.getFullYear()));
        sheet.getRange('AP2').setValue(monthNameCapitalized_(earliestMonth.getMonth()));
        SpreadsheetApp.getUi().alert(buildAnalyticsMonthRestrictionMessage_(baseDate));
        return;
      }
    }
  }

  refreshPlanningFromApi_();
  refreshPlanFactFromApi_();
}

function syncPlanFactSelectorEdit_(e) {
  const range = e.range;
  const firstRow = range.getRow();
  const lastRow = range.getLastRow();
  const firstCol = range.getColumn();
  const lastCol = range.getLastColumn();
  const intersectsSelector = firstRow <= 3 && lastRow >= 2 && firstCol <= 3 && lastCol >= 2;
  if (!intersectsSelector) return;
  const touchesPlanFactDateSelector = rangeIntersects_(range, 2, 2, 2, 3);

  if (touchesPlanFactDateSelector) {
    const props = PropertiesService.getScriptProperties();
    if (props.getProperty('_plan_fact_selector_reverting') === 'true') {
      props.deleteProperty('_plan_fact_selector_reverting');
      return;
    }

    const sheet = range.getSheet();
    const baseDate = getAnalyticsBaseDate_();
    const selectedDate = parsePlanFactSelectorDate_(sheet);
    if (!selectedDate) return;

    if (baseDate) {
      const earliestMonth = getEarliestSelectableAnalyticsMonth_(baseDate) || baseDate;
      const selectedTotal = selectedDate.getFullYear() * 12 + selectedDate.getMonth();
      const earliestTotal = earliestMonth.getFullYear() * 12 + earliestMonth.getMonth();
      if (selectedTotal < earliestTotal) {
        props.setProperty('_plan_fact_selector_reverting', 'true');
        sheet.getRange('B2').setValue(String(earliestMonth.getFullYear()));
        sheet.getRange('C2').setValue(monthNameCapitalized_(earliestMonth.getMonth()));
        SpreadsheetApp.getUi().alert(buildAnalyticsMonthRestrictionMessage_(baseDate));
        return;
      }
    }
  }

  refreshPlanFactFromApi_();
}

function syncCabinetManualEdit_(e) {
  return;
}

function syncSkuManualEdit_(e) {
  const range = e.range;
  if (range.getColumn() < 5) return;

  const sheet = range.getSheet();
  const row = range.getRow();

  // Notes in rows 2-3 — save as sku_note
  if (row >= 2 && row <= 3) {
    const sku = String(sheet.getRange(SKU_SELECTOR_CELL).getDisplayValue()).trim();
    if (!sku) return;
    const headerDate = sheet.getRange(SKU_DATE_ROW, range.getColumn()).getValue();
    if (!headerDate) return;
    const value = String(range.getDisplayValue()).trim();
    saveManualValueToApi_('sku_note', sku, 'note', headerDate, value);
    return;
  }

  const label = String(sheet.getRange(row, 1).getDisplayValue()).trim();
  if (MANUAL_SKU_FIELDS.indexOf(label) === -1) return;

  const sku = String(sheet.getRange(SKU_SELECTOR_CELL).getDisplayValue()).trim();
  if (!sku) return;

  const headerDate = sheet.getRange(SKU_DATE_ROW, range.getColumn()).getValue();
  saveManualValueToApi_('sku', sku, label, headerDate, normalizeEditedValue_(e));
}

function setSkuStatusLoading_() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(RNP_SKU_SHEET);
  if (!sheet) return;
  sheet.getRange(SKU_STATUS_RANGE).setValues([[SKU_STATUS_LOADING_VALUE, '', ''], ['', '', '']]);
}

function restoreSkuStatusFormula_() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(RNP_SKU_SHEET);
  if (!sheet) return;
  sheet.getRange(SKU_STATUS_RANGE).setFormulas([[SKU_STATUS_READY_FORMULA, '', ''], ['', '', '']]);
}

function setClusterStatusLoading_() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(RNP_CLUSTER_SHEET);
  if (!sheet) return;
  sheet.getRange(CLUSTER_STATUS_CELL).setValue(CLUSTER_STATUS_LOADING_VALUE);
}

function syncClusterNoteEdit_(e) {
  const range = e.range;
  if (range.getColumn() < 5 || range.getRow() > 3) return;

  const sheet = range.getSheet();
  const clusterKey = String(sheet.getRange(CLUSTER_SELECTOR_CELL).getDisplayValue()).trim();
  if (!clusterKey || clusterKey === 'Выберите склейку') return;

  const headerDate = sheet.getRange(CLUSTER_DATE_ROW, range.getColumn()).getValue();
  if (!toDateKey_(headerDate)) return;

  const value = sheet.getRange(1, range.getColumn()).getValue();
  saveManualValueToApi_('cluster', clusterKey, CLUSTER_NOTE_FIELD_KEY, headerDate, value);
}

function loadCabinetManualInputs_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const storeSheet = ss.getSheetByName(RNP_STORE_SHEET);
  if (!storeSheet) return;

  const lastCol = storeSheet.getLastColumn();
  if (lastCol < STORE_DATE_START_COL) return;

  const apiItems = loadManualValuesFromApi_('store', STORE_ENTITY_KEY, [STORE_FIELD_KEY]);
  const valuesByDate = indexApiItemsByDate_(apiItems, STORE_FIELD_KEY);

  for (let col = STORE_DATE_START_COL; col <= lastCol; col += 1) {
    const headerDate = storeSheet.getRange(STORE_DATE_ROW, col).getValue();
    const dateKey = toDateKey_(headerDate);
    let value = 0;

    if (Object.prototype.hasOwnProperty.call(valuesByDate, dateKey)) {
      value = valuesByDate[dateKey];
    }

    storeSheet.getRange(STORE_MANUAL_ROW, col).setValue(value);
  }
}

function loadSkuManualInputs_() {
  const startedAt = Date.now();
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const skuSheet = ss.getSheetByName(RNP_SKU_SHEET);
  if (!skuSheet) return 0;

  const sku = String(skuSheet.getRange(SKU_SELECTOR_CELL).getDisplayValue()).trim();
  if (!sku) {
    restoreSkuStatusFormula_();
    return 0;
  }

  const lastCol = skuSheet.getLastColumn();
  if (lastCol < 5) return 0;

  const labelToRow = getSheetLabelRowMap_(skuSheet);
  const apiItems = loadManualValuesFromApi_('sku', sku, MANUAL_SKU_FIELDS);
  const valuesByFieldDate = indexApiItemsByFieldDate_(apiItems);
  const headerDates = skuSheet.getRange(SKU_DATE_ROW, 5, 1, lastCol - 4).getValues()[0];
  const headerKeys = headerDates.map(toDateKey_);

  MANUAL_SKU_FIELDS.forEach((label) => {
    const targetRow = labelToRow[label];
    if (!targetRow) return;

    const rowValues = [];
    for (let idx = 0; idx < headerDates.length; idx += 1) {
      const dateKey = headerKeys[idx];
      let value = 0;

      if (
        Object.prototype.hasOwnProperty.call(valuesByFieldDate, label) &&
        Object.prototype.hasOwnProperty.call(valuesByFieldDate[label], dateKey)
      ) {
        value = valuesByFieldDate[label][dateKey];
      }

      rowValues.push(value);
    }
    skuSheet.getRange(targetRow, 5, 1, rowValues.length).setValues([rowValues]);
  });
  return Date.now() - startedAt;
}

function loadClusterNotes_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const clusterSheet = ss.getSheetByName(RNP_CLUSTER_SHEET);
  if (!clusterSheet) return;

  const clusterKey = String(clusterSheet.getRange(CLUSTER_SELECTOR_CELL).getDisplayValue()).trim();
  const lastCol = clusterSheet.getLastColumn();
  if (lastCol < 5) return;

  for (let col = 5; col <= lastCol; col += 1) {
    const headerDate = clusterSheet.getRange(CLUSTER_DATE_ROW, col).getValue();
    if (!toDateKey_(headerDate)) continue;
    clusterSheet.getRange(1, col).setValue('');
  }

  if (!clusterKey || clusterKey === 'Выберите склейку') return;

  const apiItems = loadManualValuesFromApi_('cluster', clusterKey, [CLUSTER_NOTE_FIELD_KEY]);
  const valuesByDate = indexApiItemsByDate_(apiItems, CLUSTER_NOTE_FIELD_KEY);

  for (let col = 5; col <= lastCol; col += 1) {
    const headerDate = clusterSheet.getRange(CLUSTER_DATE_ROW, col).getValue();
    const dateKey = toDateKey_(headerDate);
    if (!dateKey) continue;

    let value = '';
    if (Object.prototype.hasOwnProperty.call(valuesByDate, dateKey)) {
      value = valuesByDate[dateKey];
    }

    clusterSheet.getRange(1, col).setValue(value || '');
  }
}

function getSkuRefreshPeriod_() {
  const dateSheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(DATE_SHEET);
  if (!dateSheet) return null;

  const year = Number(dateSheet.getRange('C3').getValue());
  const monthIndex = monthIndexFromName_(dateSheet.getRange('B3').getDisplayValue());
  if (!year || monthIndex < 0) return null;

  const dateFrom = new Date(year, monthIndex, 1);
  const dateTo = getYesterdayInScriptTimeZone_();
  if (!dateTo) return null;

  if (dateTo.getTime() < dateFrom.getTime()) {
    return {
      dateFrom: dateFrom,
      dateTo: dateFrom,
    };
  }

  return {
    dateFrom: dateFrom,
    dateTo: dateTo,
  };
}

function getYesterdayInScriptTimeZone_() {
  const todayKey = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd');
  const parts = todayKey.split('-');
  if (parts.length !== 3) return null;

  const year = Number(parts[0]);
  const month = Number(parts[1]);
  const day = Number(parts[2]);
  if (!year || !month || !day) return null;

  const today = new Date(year, month - 1, day);
  today.setDate(today.getDate() - 1);
  return today;
}

function refreshSkuSheetFromApi_(forceFull) {
  const startedAt = Date.now();
  const config = getApiConfig_();
  if (!config) {
    PropertiesService.getScriptProperties().setProperty('_last_sku_debug', 'no config | ' + new Date().toISOString());
    return 0;
  }
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const skuSheet = ss.getSheetByName(RNP_SKU_SHEET);
  const payload = {
    spreadsheet_id: ss.getId(),
    vendor_code: skuSheet ? String(skuSheet.getRange(SKU_SELECTOR_CELL).getDisplayValue()).trim() : '',
  };
  if (!payload.vendor_code) {
    restoreSkuStatusFormula_();
    return 0;
  }
  const period = getSkuRefreshPeriod_();
  if (period) {
    payload.date_from = toDateKey_(period.dateFrom);
    payload.date_to = toDateKey_(period.dateTo);
  }
  if (forceFull) payload.force_full = true;
  try {
    var result = postJsonApi_('/api/v1/sheets/refresh-rnp-sku', payload);
    PropertiesService.getScriptProperties().setProperty('_last_sku_debug',
      'OK url=' + config.baseUrl + ' payload=' + JSON.stringify(payload) + ' result=' + JSON.stringify(result) + ' | ' + new Date().toISOString());
  } catch (err) {
    PropertiesService.getScriptProperties().setProperty('_last_sku_debug',
      'ERROR: ' + err.message + ' url=' + config.baseUrl + ' payload=' + JSON.stringify(payload) + ' | ' + new Date().toISOString());
  }
  return Date.now() - startedAt;
}

function refreshRnpStoreFromApi_() {
  const config = getApiConfig_();
  if (!config) return;
  postJsonApi_('/api/v1/sheets/refresh-rnp-store', {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
  });
}

function refreshClusterSheetFromApi_(forceFull) {
  const config = getApiConfig_();
  if (!config) return;
  const payload = {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
  };
  const period = getSkuRefreshPeriod_();
  if (period) {
    payload.date_from = toDateKey_(period.dateFrom);
    payload.date_to = toDateKey_(period.dateTo);
  }
  if (forceFull) payload.force_full = true;
  postJsonApi_('/api/v1/sheets/refresh-rnp-cluster', payload);
}

function refreshPlanningFromApi_() {
  const config = getApiConfig_();
  if (!config) return;
  postJsonApi_('/api/v1/sheets/refresh-planning', {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
  });
}

function refreshPlanFactFromApi_() {
  const config = getApiConfig_();
  if (!config) return;
  postJsonApi_('/api/v1/sheets/refresh-plan-fact', {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
  });
}

function refreshDateDependentFromApi_() {
  const config = getApiConfig_();
  if (!config) return;
  postJsonApi_('/api/v1/sheets/refresh-date-dependent', {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
  });
}

function saveManualValueToApi_(entityType, entityKey, fieldKey, reportDate, value) {
  const config = getApiConfig_();
  if (!config) return false;

  const dateKey = toDateKey_(reportDate);
  if (!dateKey) return false;

  postJsonApi_('/api/v1/sheets/manual-inputs/save', {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
    entity_type: entityType,
    entity_key: entityKey,
    field_key: fieldKey,
    report_date: dateKey,
    value: value,
  });
  return true;
}

function loadManualValuesFromApi_(entityType, entityKey, fieldKeys) {
  const config = getApiConfig_();
  if (!config || !entityKey) return [];

  const response = postJsonApi_('/api/v1/sheets/manual-inputs/load', {
    spreadsheet_id: SpreadsheetApp.getActiveSpreadsheet().getId(),
    entity_type: entityType,
    entity_key: entityKey,
    field_keys: fieldKeys || [],
  });
  return response && response.items ? response.items : [];
}

function getSheetLabelRowMap_(sheet) {
  const labels = sheet.getRange(1, 1, sheet.getLastRow(), 1).getDisplayValues();
  const result = {};
  labels.forEach((row, index) => {
    const label = String(row[0]).trim();
    if (label) result[label] = index + 1;
  });
  return result;
}

function normalizeEditedValue_(e) {
  if (typeof e.value !== 'undefined') return e.value;
  return e.range.getValue();
}

function indexApiItemsByDate_(items, fieldKey) {
  const result = {};
  items.forEach((item) => {
    if (fieldKey && item.field_key !== fieldKey) return;
    const dateKey = toDateKey_(item.report_date);
    if (dateKey) result[dateKey] = item.value;
  });
  return result;
}

function indexApiItemsByFieldDate_(items) {
  const result = {};
  items.forEach((item) => {
    const fieldKey = item.field_key;
    const dateKey = toDateKey_(item.report_date);
    if (!fieldKey || !dateKey) return;
    if (!result[fieldKey]) result[fieldKey] = {};
    result[fieldKey][dateKey] = item.value;
  });
  return result;
}

function getApiConfig_() {
  const cache = CacheService.getDocumentCache();
  const cachedConfig = cache.get(API_CONFIG_CACHE_KEY);
  if (cachedConfig) {
    try {
      return JSON.parse(cachedConfig);
    } catch (error) {
      cache.remove(API_CONFIG_CACHE_KEY);
    }
  }

  const sheetConfig = readServiceConfigFromSheet_();
  if (sheetConfig.baseUrl && sheetConfig.apiKey) {
    cache.put(API_CONFIG_CACHE_KEY, JSON.stringify(sheetConfig), API_CONFIG_CACHE_TTL_SECONDS);
    return sheetConfig;
  }

  const props = PropertiesService.getScriptProperties();
  const baseUrl = String(props.getProperty('SHEETS_API_BASE_URL') || '').trim().replace(/\/+$/, '');
  const apiKey = String(props.getProperty('SHEETS_API_KEY') || '').trim();
  if (!baseUrl || !apiKey) return null;
  const propsConfig = { baseUrl: baseUrl, apiKey: apiKey };
  cache.put(API_CONFIG_CACHE_KEY, JSON.stringify(propsConfig), API_CONFIG_CACHE_TTL_SECONDS);
  return propsConfig;
}

function readServiceConfigFromSheet_() {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SERVICE_CONFIG_SHEET);
  if (!sheet) return { baseUrl: '', apiKey: '' };

  const lastRow = Math.max(sheet.getLastRow(), 1);
  const values = sheet.getRange(1, 1, lastRow, 2).getDisplayValues();
  const map = {};
  values.forEach((row) => {
    const key = String(row[0] || '').trim();
    if (!key || key === 'key') return;
    map[key] = String(row[1] || '').trim();
  });

  return {
    baseUrl: String(map.SHEETS_API_BASE_URL || '').trim().replace(/\/+$/, ''),
    apiKey: String(map.SHEETS_API_KEY || '').trim(),
  };
}

function rememberServiceTimings_(timings) {
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SERVICE_CONFIG_SHEET);
  if (!sheet || !timings) return;

  const lastRow = Math.max(sheet.getLastRow(), 1);
  const values = sheet.getRange(1, 1, lastRow, 2).getDisplayValues();
  const rowByKey = {};
  values.forEach((row, idx) => {
    const key = String(row[0] || '').trim();
    if (key) rowByKey[key] = idx + 1;
  });

  const appendRows = [];
  Object.keys(timings).forEach((key) => {
    const value = timings[key];
    if (value === null || typeof value === 'undefined') return;

    const row = rowByKey[key];
    if (row) {
      sheet.getRange(row, 2).setValue(value);
    } else {
      appendRows.push([key, value]);
    }
  });

  if (appendRows.length) {
    sheet.getRange(lastRow + 1, 1, appendRows.length, 2).setValues(appendRows);
  }
}

function postJsonApi_(path, payload) {
  const config = getApiConfig_();
  if (!config) return null;

  const lock = LockService.getDocumentLock();
  lock.waitLock(30000);

  let response;
  try {
    response = UrlFetchApp.fetch(config.baseUrl + path, {
      method: 'post',
      contentType: 'application/json',
      headers: { 'X-API-Key': config.apiKey },
      payload: JSON.stringify(payload),
      muteHttpExceptions: true,
    });
  } finally {
    lock.releaseLock();
  }

  const code = response.getResponseCode();
  const text = response.getContentText();
  if (code >= 200 && code < 300) {
    return text ? JSON.parse(text) : null;
  }

  throw new Error('API request failed (' + code + '): ' + text);
}

function toDateKey_(value) {
  if (!value) return '';
  const date = value instanceof Date ? value : new Date(value);
  if (!(date instanceof Date) || Number.isNaN(date.getTime())) return '';
  return Utilities.formatDate(date, Session.getScriptTimeZone(), 'yyyy-MM-dd');
}
