'use strict';

const componentSettings = {
  inputIds: {
    DIVIDER: ['divider-top', 'divider-bottom'],
    RC: ['rc-resistance', 'rc-capacitance'],
  },

  fromInput(text) {
    const input = text.trim();
    if (!/^(?:\d+(?:[.,]\d{1,3})?|[.,]\d{1,3})$/.test(input)) return null;
    const value = Math.round(Number(input.replace(',', '.')) * 1000);
    return this.validValue(value) ? value : null;
  },

  validValue(value) {
    return Number.isInteger(value) && value >= 1 && value <= 100000000;
  },

  error(type, values) {
    if (values == null) return '';
    if (!Object.hasOwn(this.inputIds, type)) return 'Custom components are available for divider and RC tests.';
    if (!Array.isArray(values) || values.length !== 2 || !values.every(value => this.validValue(value))) {
      return 'Enter both component values from 0.001 to 100,000 with up to three decimal places.';
    }
    if (type === 'RC') {
      const tau = values[0] * values[1] / 1e9;
      if (tau < 0.1 || tau > 2) return 'Choose RC values with an expected time constant from 0.1 to 2 s.';
    }
    return '';
  },

  same(a, b) {
    if (a == null) return b == null;
    return Array.isArray(b) && b.length === 2 && a[0] === b[0] && a[1] === b[1];
  },
};

if (typeof module !== 'undefined') module.exports = componentSettings;
