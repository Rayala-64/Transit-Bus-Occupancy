"use client";

import "leaflet/dist/leaflet.css";

import L, { type LatLngBoundsExpression } from "leaflet";
import { useEffect, useRef } from "react";
import { CircleMarker, MapContainer, Marker, Polyline, TileLayer, Tooltip, useMap, useMapEvents } from "react-leaflet";

import { busLabel, levelColor, pctText } from "@/lib/crowding";
import { nextGlide, type Glide } from "@/lib/glide";
import { isComplete, legOf, type TripSelection } from "@/lib/selection";
import type { Bus, Route } from "@/types/transit";

const BENGALURU: [number, number] = [12.9716, 77.5946];
const ACCENT = "#a78bfa";
const GREY = "#64748b";

// A bus symbol (the Material "directions bus" outline) on a badge whose colour shows how full the bus is.
// Icons are cached: there are only a few colour/state combinations.
const BUS_GLYPH =
  '<svg viewBox="0 0 24 24" width="20" height="20" fill="#fff" aria-hidden="true"><path d="M4 16c0 .88.39 1.67 1 2.22V20a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1h8v1a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1.78c.61-.55 1-1.34 1-2.22V6c0-3.5-3.58-4-8-4s-8 .5-8 4v10zm3.5 1a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm9 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zM6 11V6h12v5H6z"/></svg>';
const iconCache = new Map<string, L.DivIcon>();

function busIcon(color: string, selected: boolean, high: boolean): L.DivIcon {
  const key = `${color}|${selected}|${high}`;
  let icon = iconCache.get(key);
  if (!icon) {
    icon = L.divIcon({
      className: "bus-marker",
      html: `<div class="bus-badge${selected ? " bus-selected" : ""}${high ? " bus-high" : ""}" style="background:${color}">${BUS_GLYPH}</div>`,
      iconSize: [32, 32],
      iconAnchor: [16, 16],
      tooltipAnchor: [0, -16],
    });
    iconCache.set(key, icon);
  }
  return icon;
}

interface Props {
  routes: Route[];
  buses: Bus[];
  selection: TripSelection; // commuter's trip (all null in the operator view)
  highlightRouteId: string | null; // operator's route filter
  selectedBusId: string | null;
  onSelectBus: (vehicleId: string) => void;
}

/** Moves the map to fit the given points whenever `fitKey` changes (new trip, new route filter, routes loaded). */
function FitTo({ fitKey, points }: { fitKey: string; points: [number, number][] }) {
  const map = useMap();
  useEffect(() => {
    if (points.length > 1) map.fitBounds(points as LatLngBoundsExpression, { padding: [40, 40], maxZoom: 15 });
    // only when the key changes, not on every new bus position
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitKey, map]);
  return null;
}

/** A bus icon that slides for about as long as updates are apart, so it keeps moving between them. */
function BusMarker({ bus, selected, onSelect }: { bus: Bus; selected: boolean; onSelect: (vehicleId: string) => void }) {
  const marker = useRef<L.Marker>(null);
  const glide = useRef<Glide>(undefined);
  const high = bus.crowding_level === "HIGH";

  useEffect(() => {
    glide.current = nextGlide(glide.current, bus.telemetry_time, performance.now());
    const element = marker.current?.getElement();
    if (element) element.style.transitionDuration = `${glide.current.seconds}s`;
  });

  return (
    <Marker
      ref={marker}
      position={[bus.latitude, bus.longitude]}
      icon={busIcon(levelColor(bus.crowding_level), selected, high)}
      zIndexOffset={selected ? 1000 : high ? 500 : 0}
      eventHandlers={{ click: () => onSelect(bus.vehicle_id) }}
    >
      <Tooltip direction="top">
        {busLabel(bus.vehicle_id)} · {pctText(bus.occupancy_pct)} full
      </Tooltip>
    </Marker>
  );
}

/** Zooming moves every icon on screen. Without this they would slide there slowly and drift off their roads. */
function NoGlideWhileZooming() {
  const map = useMapEvents({
    zoomstart: () => map.getContainer().classList.add("map-zooming"),
    zoomend: () => {
      requestAnimationFrame(() => requestAnimationFrame(() => map.getContainer().classList.remove("map-zooming")));
    },
  });
  return null;
}

export default function TransitMap({ routes, buses, selection, highlightRouteId, selectedBusId, onSelectBus }: Props) {
  const activeLeg = legOf(routes, selection);
  const complete = isComplete(selection);
  const activeStops = activeLeg
    ? activeLeg.stops.filter((s) => (complete ? s.sequence >= selection.fromSeq && s.sequence <= selection.toSeq : true))
    : [];

  let fitKey = "all";
  let fitPoints: [number, number][] = routes.flatMap((r) => r.directions.flatMap((d) => [d.polyline[0], d.polyline[d.polyline.length - 1]])).filter(Boolean);
  if (activeLeg) {
    fitKey = `${selection.routeId}|${selection.directionId}|${selection.fromSeq}|${selection.toSeq}`;
    fitPoints = (complete ? activeStops.map((s) => [s.lat, s.lon] as [number, number]) : activeLeg.polyline) as [number, number][];
  } else if (highlightRouteId) {
    fitKey = `route|${highlightRouteId}`;
    fitPoints = routes.filter((r) => r.route_id === highlightRouteId).flatMap((r) => r.directions.flatMap((d) => d.polyline));
  }

  const from = complete ? activeStops[0] : null;
  const to = complete ? activeStops[activeStops.length - 1] : null;

  return (
    <MapContainer center={BENGALURU} zoom={11} className="h-full w-full" scrollWheelZoom>
      <TileLayer attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      <FitTo fitKey={fitKey} points={fitPoints} />
      <NoGlideWhileZooming />

      {routes.flatMap((route) =>
        route.directions.map((direction) => {
          const isActiveLeg = route.route_id === selection.routeId && direction.direction_id === selection.directionId;
          const isHighlighted = route.route_id === highlightRouteId;
          return (
            <Polyline
              key={`${route.route_id}-${direction.direction_id}-${isActiveLeg || isHighlighted}`}
              positions={direction.polyline}
              pathOptions={{ color: isActiveLeg || isHighlighted ? ACCENT : GREY, weight: isActiveLeg ? 5 : isHighlighted ? 4 : 3, opacity: isActiveLeg || isHighlighted ? 0.95 : 0.55 }}
            />
          );
        }),
      )}

      {activeStops.map((stop) => {
        const isEnd = stop === from || stop === to;
        return (
          <CircleMarker
            key={`stop-${stop.stop_id}-${stop.sequence}-${isEnd}`}
            center={[stop.lat, stop.lon]}
            radius={isEnd ? 7 : 3.5}
            pathOptions={{ color: ACCENT, weight: 2, fillColor: isEnd ? ACCENT : "#fff", fillOpacity: 1 }}
          >
            <Tooltip permanent={isEnd} direction="top" offset={[0, -6]}>
              {isEnd ? `${stop === from ? "From" : "To"}: ${stop.name}` : stop.name}
            </Tooltip>
          </CircleMarker>
        );
      })}

      {buses.map((bus) => (
        <BusMarker key={bus.vehicle_id} bus={bus} selected={bus.vehicle_id === selectedBusId} onSelect={onSelectBus} />
      ))}
    </MapContainer>
  );
}
