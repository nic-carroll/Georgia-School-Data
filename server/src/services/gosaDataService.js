const fs = require('fs');
const path = require('path');

const DATA_DIR = path.join(__dirname, '..', '..', 'data', 'gosa');
const MULTIYEAR_JSON = path.join(DATA_DIR, 'gosa_multiyear_database.json');
const COMPREHENSIVE_JSON = path.join(DATA_DIR, 'georgia_comprehensive_db.json');
const MASTER_JSON = path.join(DATA_DIR, 'georgia_schools_master.json');
const REPORT_FILE = path.join(DATA_DIR, 'latest_update_report.json');

class GOSADataService {
  getMasterData() {
    const fileToLoad = fs.existsSync(COMPREHENSIVE_JSON) ? COMPREHENSIVE_JSON : MASTER_JSON;
    if (fs.existsSync(fileToLoad)) {
      try {
        const raw = fs.readFileSync(fileToLoad, 'utf-8');
        return JSON.parse(raw);
      } catch (err) {
        console.error('Error reading Georgia school directory file:', err);
      }
    }
    return { districts: [], allSchools: [] };
  }

  getMultiyearData() {
    if (fs.existsSync(MULTIYEAR_JSON)) {
      try {
        const raw = fs.readFileSync(MULTIYEAR_JSON, 'utf-8');
        return JSON.parse(raw);
      } catch (err) {
        console.error('Error reading gosa_multiyear_database.json:', err);
      }
    }
    return { categories: [], actRecords: [] };
  }

  getDistricts() {
    const master = this.getMasterData();
    return master.districts || [];
  }

  getAllSchools() {
    const master = this.getMasterData();
    return master.allSchools || [];
  }

  searchSchools(query) {
    if (!query) return this.getAllSchools().slice(0, 50);
    const q = query.toLowerCase().trim();
    const all = this.getAllSchools();

    return all.filter(
      (s) =>
        s.name.toLowerCase().includes(q) ||
        s.districtName.toLowerCase().includes(q) ||
        s.code.toLowerCase().includes(q) ||
        s.districtCode.toLowerCase().includes(q)
    );
  }

  getSchoolsByDistrict(districtCodeOrName) {
    const master = this.getMasterData();
    const target = master.districts.find(
      (d) =>
        d.code === districtCodeOrName ||
        d.name.toLowerCase() === districtCodeOrName.toLowerCase() ||
        d.name.toLowerCase().includes(districtCodeOrName.toLowerCase())
    );

    return target ? target.schools : [];
  }

  getSchoolDetails(schoolNameOrCode) {
    const master = this.getMasterData();
    const sch = master.allSchools.find(
      (s) =>
        s.code === schoolNameOrCode ||
        s.name.toLowerCase() === schoolNameOrCode.toLowerCase()
    );

    return sch || null;
  }

  getMultiYearTrends(category = 'act', districtCode = '636', schoolName = 'Evans High School') {
    const multiyear = this.getMultiyearData();
    const districtSchools = this.getSchoolsByDistrict(districtCode);
    const years = ['2020-2021', '2021-2022', '2022-2023', '2023-2024', '2024-2025'];

    const findActRecord = (dCode, sName) => {
      if (!multiyear.actRecords) return null;
      return (
        multiyear.actRecords.find(
          (r) =>
            r.districtCode === dCode &&
            r.schoolName.toLowerCase() === sName.toLowerCase()
        ) ||
        multiyear.actRecords.find(
          (r) =>
            r.districtCode === dCode &&
            r.schoolName.toLowerCase().includes(sName.toLowerCase())
        ) ||
        null
      );
    };

    const realActRecord = category === 'act' ? findActRecord(districtCode, schoolName) : null;

    const selectedTrend = [];
    const districtTrend = [];
    const stateTrend = [];
    const peerTrends = [];

    years.forEach((yr) => {
      const rec = realActRecord && realActRecord.years ? realActRecord.years[yr] : null;
      selectedTrend.push({ year: yr, value: rec ? rec.schoolScore : null });
      districtTrend.push({ year: yr, value: rec ? rec.districtScore : null });
      stateTrend.push({ year: yr, value: rec ? rec.stateScore : null });
    });

    if (category === 'act') {
      const peers = districtSchools.filter(
        (s) => s.name.toLowerCase() !== schoolName.toLowerCase()
      );
      peers.forEach((p) => {
        const peerAct = findActRecord(districtCode, p.name);
        if (!peerAct) return;
        const pTrend = years.map((yr) => ({
          year: yr,
          value: peerAct.years && peerAct.years[yr] ? peerAct.years[yr].schoolScore : null
        }));
        peerTrends.push({ schoolName: p.name, trend: pTrend });
      });
    }

    return {
      category,
      districtCode,
      schoolName,
      years,
      selectedTrend,
      districtTrend,
      stateTrend,
      peerTrends
    };
  }

  getLatestUpdateReport() {
    if (fs.existsSync(REPORT_FILE)) {
      try {
        const content = fs.readFileSync(REPORT_FILE, 'utf-8');
        return JSON.parse(content);
      } catch (err) {
        console.error('Error reading latest update report:', err);
      }
    }
    return { timestamp: new Date().toISOString(), total_tracked_files: 0 };
  }
}

module.exports = new GOSADataService();
