// Gibt die Byte-Positionen der von Nova (ets2.py) gelesenen Felder als JSON aus.
// Wird im GitHub-Build gegen den Header des Plugins kompiliert; ets2/layout_test.py vergleicht.
#include <cstdio>
#include <cstddef>
#include "scs-telemetry-common.hpp"

#define F(name, path) std::printf("%s\"%s\": %zu", first ? "" : ",\n", name, offsetof(scsTelemetryMap_t, path)); first = false;
int main() {
    bool first = true;
    std::printf("{\n");
    F("sdkActive", sdkActive)
    F("paused", paused)
    F("telemetry_plugin_revision", scs_values.telemetry_plugin_revision)
    F("game", scs_values.game)
    F("time_abs", common_ui.time_abs)
    F("gearDashboard", truck_i.gearDashboard)
    F("fuelCapacity", config_f.fuelCapacity)
    F("speed", truck_f.speed)
    F("engineRpm", truck_f.engineRpm)
    F("userThrottle", truck_f.userThrottle)
    F("userBrake", truck_f.userBrake)
    F("cruiseControlSpeed", truck_f.cruiseControlSpeed)
    F("airPressure", truck_f.airPressure)
    F("fuel", truck_f.fuel)
    F("fuelRange", truck_f.fuelRange)
    F("wearEngine", truck_f.wearEngine)
    F("wearTransmission", truck_f.wearTransmission)
    F("wearCabin", truck_f.wearCabin)
    F("wearChassis", truck_f.wearChassis)
    F("wearWheels", truck_f.wearWheels)
    F("truckOdometer", truck_f.truckOdometer)
    F("routeDistance", truck_f.routeDistance)
    F("routeTime", truck_f.routeTime)
    F("speedLimit", truck_f.speedLimit)
    F("cargoDamage", job_f.cargoDamage)
    F("parkBrake", truck_b.parkBrake)
    F("airPressureWarning", truck_b.airPressureWarning)
    F("fuelWarning", truck_b.fuelWarning)
    F("engineEnabled", truck_b.engineEnabled)
    F("blinkerLeftOn", truck_b.blinkerLeftOn)
    F("blinkerRightOn", truck_b.blinkerRightOn)
    F("lightsBeamLow", truck_b.lightsBeamLow)
    F("lightsBeamHigh", truck_b.lightsBeamHigh)
    F("lightsHazard", truck_b.lightsHazard)
    F("cruiseControl", truck_b.cruiseControl)
    F("coordinateX", truck_dp.coordinateX)
    F("coordinateY", truck_dp.coordinateY)
    F("coordinateZ", truck_dp.coordinateZ)
    F("rotationX", truck_dp.rotationX)
    F("truckBrand", config_s.truckBrand)
    F("truckName", config_s.truckName)
    F("cargo", config_s.cargo)
    F("cityDstId", config_s.cityDstId)
    F("cityDst", config_s.cityDst)
    F("compDst", config_s.compDst)
    F("citySrc", config_s.citySrc)
    F("compSrc", config_s.compSrc)
    F("jobIncome", config_ull.jobIncome)
    F("onJob", special_b.onJob)
    std::printf(",\n\"__revision\": %d,\n\"__size\": %zu\n}\n", (int)PLUGIN_REVID, sizeof(scsTelemetryMap_t));
    return 0;
}
