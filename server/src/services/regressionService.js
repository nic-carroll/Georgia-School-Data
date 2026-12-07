const fs = require('fs');
const path = require('path');

const SERVER_REG_DIR = path.join(__dirname, '..', '..', 'data', 'gosa', 'regression');
const CLIENT_REG_DIR = path.join(__dirname, '..', '..', '..', 'client', 'data', 'regression');

function resolveRegressionDir() {
  if (fs.existsSync(path.join(CLIENT_REG_DIR, '_meta.json'))) return CLIENT_REG_DIR;
  if (fs.existsSync(path.join(SERVER_REG_DIR, '_meta.json'))) return SERVER_REG_DIR;
  return CLIENT_REG_DIR;
}

class RegressionService {
  getMeta() {
    const metaFile = path.join(resolveRegressionDir(), '_meta.json');
    if (!fs.existsSync(metaFile)) return null;
    try {
      return JSON.parse(fs.readFileSync(metaFile, 'utf-8'));
    } catch (err) {
      console.error('Error reading regression _meta.json:', err);
      return null;
    }
  }

  getRegressionData(comboKey = 'EOG_english-language-arts_2025-26_03') {
    const safeKey = path.basename(comboKey).replace(/\.json$/i, '');
    const target = path.join(resolveRegressionDir(), `${safeKey}.json`);
    if (fs.existsSync(target)) {
      try {
        return JSON.parse(fs.readFileSync(target, 'utf-8'));
      } catch (err) {
        console.error(`Error reading regression model ${safeKey}:`, err);
      }
    }
    return null;
  }

  getLikeSchools(schoolNameOrCode, margin = 10.0, comboKey = 'EOG_english-language-arts_2025-26_03') {
    const regData = this.getRegressionData(comboKey);
    if (!regData || !Array.isArray(regData.points)) return [];

    const q = (schoolNameOrCode || '').toLowerCase().trim();
    const targetSchool = regData.points.find(
      (s) => s.code.toLowerCase() === q || s.name.toLowerCase() === q
    );

    if (!targetSchool) return [];

    const { slope, intercept } = regData.ols;
    const withResiduals = regData.points
      .filter((s) => Math.abs(s.x - targetSchool.x) <= margin)
      .map((s) => ({
        ...s,
        predicted: Math.round((slope * s.x + intercept) * 10) / 10,
        residual: Math.round((s.y - (slope * s.x + intercept)) * 10) / 10
      }))
      .sort((a, b) => b.residual - a.residual);

    return {
      targetSchool: withResiduals.find((s) => s.code === targetSchool.code) || targetSchool,
      peerGroup: withResiduals
    };
  }
}

module.exports = new RegressionService();
