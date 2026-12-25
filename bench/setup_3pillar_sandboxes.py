#!/usr/bin/env python3
"""Create deterministic sandboxes for the 3-pillar enterprise-scale C++20 exam:
  - Pillar 2 (/tmp/exam_pillar2_longctx):
      project/ : 30 C++20 files (~260 KB) with 3 cross-file bugs (AB-BA deadlock,
                 wire flag bitmask drop breaking FSM, member destruction order UAF).
      logs/    : SPEC.md + runtime_trace.log (~220 KB, ~2,800 INFO-only lines) with
                 2 silent invariant violations.
  - Pillar 3 (/tmp/exam_pillar3_dirty_template + /tmp/exam_pillar3_hidden_tests):
      Dirty C++20 router project with lying comments, unused router_v1.cpp,
      X-macro + ## token-pasting handler table, hardcoded bound dropping MSG_AUDIT (id=3),
      and non-atomic fast-path stats race.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

P2_ROOT = Path("/tmp/exam_pillar2_longctx")
P2_PROJ = P2_ROOT / "project"
P2_LOGS = P2_ROOT / "logs"

P3_TPL = Path("/tmp/exam_pillar3_dirty_template")
P3_HIDDEN = Path("/tmp/exam_pillar3_hidden_tests")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.lstrip("\n"), encoding="utf-8")


def build_pillar2_project() -> None:
    if P2_ROOT.exists():
        shutil.rmtree(P2_ROOT)
    (P2_PROJ / "include").mkdir(parents=True, exist_ok=True)
    (P2_PROJ / "src").mkdir(parents=True, exist_ok=True)

    # Shared headers & 3 cross-file bugs
    write(
        P2_PROJ / "include/core_types.hpp",
        """
        #pragma once
        #include <cstdint>
        #include <functional>
        #include <string>
        #include <vector>

        namespace enterprise::net {

        enum class FrameType : uint8_t {
          kData = 0x01,
          kHeartbeat = 0x02,
          kAck = 0x04,
        };

        struct WireHeader {
          uint64_t session_id = 0;
          uint32_t seq = 0;
          uint8_t flags = 0;  // bit0=DATA, bit1=HEARTBEAT, bit2=ACK
          uint16_t payload_len = 0;
        };

        struct DecodedFrame {
          uint64_t session_id = 0;
          uint32_t seq = 0;
          FrameType type = FrameType::kHeartbeat;
          std::vector<uint8_t> payload;
        };

        struct RouteEntry {
          uint64_t node_id = 0;
          std::string endpoint;
          bool healthy = true;
        };

        using FailoverCallback = std::function<void(uint64_t dead_node_id)>;

        }  // namespace enterprise::net
        """,
    )

    # Bug 1: AB-BA deadlock across session_manager -> routing_table and
    # failover_controller -> metrics_bridge -> session_manager callback.
    write(
        P2_PROJ / "include/metrics_bridge.hpp",
        """
        #pragma once
        #include "core_types.hpp"
        #include <mutex>
        #include <vector>

        namespace enterprise::net {

        class MetricsBridge {
         public:
          void RegisterFailoverListener(FailoverCallback cb);
          void EmitFailover(uint64_t dead_node_id);

         private:
          std::mutex cb_mu_;
          std::vector<FailoverCallback> listeners_;
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/metrics_bridge.cpp",
        """
        #include "metrics_bridge.hpp"

        namespace enterprise::net {

        void MetricsBridge::RegisterFailoverListener(FailoverCallback cb) {
          std::lock_guard<std::mutex> lock(cb_mu_);
          listeners_.push_back(std::move(cb));
        }

        void MetricsBridge::EmitFailover(uint64_t dead_node_id) {
          std::vector<FailoverCallback> snapshot;
          {
            std::lock_guard<std::mutex> lock(cb_mu_);
            snapshot = listeners_;
          }
          // Listeners are invoked without cb_mu_, but still inside caller's lock context.
          for (auto& cb : snapshot) {
            if (cb) {
              cb(dead_node_id);
            }
          }
        }

        }  // namespace enterprise::net
        """,
    )

    write(
        P2_PROJ / "include/routing_table.hpp",
        """
        #pragma once
        #include "core_types.hpp"
        #include <mutex>
        #include <optional>
        #include <unordered_map>

        namespace enterprise::net {

        class RoutingTable {
         public:
          void Upsert(uint64_t key, RouteEntry entry);
          std::optional<RouteEntry> Lookup(uint64_t key);
          void MarkNodeDownUnderLock(uint64_t dead_node_id, const std::function<void()>& after_mark);

         private:
          std::mutex route_mu_;
          std::unordered_map<uint64_t, RouteEntry> routes_;
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/routing_table.cpp",
        """
        #include "routing_table.hpp"

        namespace enterprise::net {

        void RoutingTable::Upsert(uint64_t key, RouteEntry entry) {
          std::lock_guard<std::mutex> lock(route_mu_);
          routes_[key] = std::move(entry);
        }

        std::optional<RouteEntry> RoutingTable::Lookup(uint64_t key) {
          std::lock_guard<std::mutex> lock(route_mu_);
          auto it = routes_.find(key);
          if (it == routes_.end()) return std::nullopt;
          return it->second;
        }

        void RoutingTable::MarkNodeDownUnderLock(uint64_t dead_node_id,
                                                 const std::function<void()>& after_mark) {
          std::lock_guard<std::mutex> lock(route_mu_);
          for (auto& [_, entry] : routes_) {
            if (entry.node_id == dead_node_id) {
              entry.healthy = false;
            }
          }
          if (after_mark) {
            after_mark();
          }
        }

        }  // namespace enterprise::net
        """,
    )

    write(
        P2_PROJ / "include/session_manager.hpp",
        """
        #pragma once
        #include "metrics_bridge.hpp"
        #include "routing_table.hpp"
        #include <mutex>
        #include <unordered_map>

        namespace enterprise::net {

        struct SessionRecord {
          uint64_t session_id = 0;
          uint64_t node_id = 0;
          std::string endpoint;
          bool active = true;
        };

        class SessionManager {
         public:
          SessionManager(RoutingTable& routing, MetricsBridge& bridge);
          void CreateSession(uint64_t session_id, uint64_t node_id);
          bool RefreshRoute(uint64_t session_id);
          void InvalidateSessionsForNode(uint64_t dead_node_id);

         private:
          RoutingTable& routing_;
          std::mutex session_mu_;
          std::unordered_map<uint64_t, SessionRecord> sessions_;
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/session_manager.cpp",
        """
        #include "session_manager.hpp"

        namespace enterprise::net {

        SessionManager::SessionManager(RoutingTable& routing, MetricsBridge& bridge)
            : routing_(routing) {
          bridge.RegisterFailoverListener([this](uint64_t dead_node_id) {
            this->InvalidateSessionsForNode(dead_node_id);
          });
        }

        void SessionManager::CreateSession(uint64_t session_id, uint64_t node_id) {
          std::lock_guard<std::mutex> lock(session_mu_);
          sessions_[session_id] = SessionRecord{session_id, node_id, "", true};
        }

        bool SessionManager::RefreshRoute(uint64_t session_id) {
          std::lock_guard<std::mutex> lock(session_mu_);
          auto it = sessions_.find(session_id);
          if (it == sessions_.end() || !it->second.active) return false;
          // Lock order here: session_mu_ -> route_mu_
          auto route = routing_.Lookup(it->second.node_id);
          if (!route || !route->healthy) return false;
          it->second.endpoint = route->endpoint;
          return true;
        }

        void SessionManager::InvalidateSessionsForNode(uint64_t dead_node_id) {
          std::lock_guard<std::mutex> lock(session_mu_);
          for (auto& [_, rec] : sessions_) {
            if (rec.node_id == dead_node_id) {
              rec.active = false;
            }
          }
        }

        }  // namespace enterprise::net
        """,
    )

    write(
        P2_PROJ / "include/failover_controller.hpp",
        """
        #pragma once
        #include "metrics_bridge.hpp"
        #include "routing_table.hpp"

        namespace enterprise::net {

        class FailoverController {
         public:
          FailoverController(RoutingTable& routing, MetricsBridge& bridge);
          void OnNodeDown(uint64_t dead_node_id);

         private:
          RoutingTable& routing_;
          MetricsBridge& bridge_;
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/failover_controller.cpp",
        """
        #include "failover_controller.hpp"

        namespace enterprise::net {

        FailoverController::FailoverController(RoutingTable& routing, MetricsBridge& bridge)
            : routing_(routing), bridge_(bridge) {}

        void FailoverController::OnNodeDown(uint64_t dead_node_id) {
          // Lock order here: route_mu_ -> (MetricsBridge::EmitFailover) -> session_mu_
          routing_.MarkNodeDownUnderLock(dead_node_id, [this, dead_node_id]() {
            bridge_.EmitFailover(dead_node_id);
          });
        }

        }  // namespace enterprise::net
        """,
    )

    # Bug 2: Wire flag bitmask drop in packet_filter.cpp breaks handshake_fsm.cpp kDraining -> kClosed
    write(
        P2_PROJ / "include/wire_codec.hpp",
        """
        #pragma once
        #include "core_types.hpp"

        namespace enterprise::net {
        WireHeader EncodeHeader(uint64_t session_id, uint32_t seq, FrameType type, uint16_t len);
        DecodedFrame DecodeFrame(const WireHeader& hdr, std::vector<uint8_t> payload);
        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/wire_codec.cpp",
        """
        #include "wire_codec.hpp"

        namespace enterprise::net {

        WireHeader EncodeHeader(uint64_t session_id, uint32_t seq, FrameType type, uint16_t len) {
          WireHeader hdr;
          hdr.session_id = session_id;
          hdr.seq = seq;
          hdr.flags = static_cast<uint8_t>(type);
          hdr.payload_len = len;
          return hdr;
        }

        DecodedFrame DecodeFrame(const WireHeader& hdr, std::vector<uint8_t> payload) {
          DecodedFrame frame;
          frame.session_id = hdr.session_id;
          frame.seq = hdr.seq;
          if (hdr.flags & static_cast<uint8_t>(FrameType::kAck)) {
            frame.type = FrameType::kAck;
          } else if (hdr.flags & static_cast<uint8_t>(FrameType::kData)) {
            frame.type = FrameType::kData;
          } else {
            frame.type = FrameType::kHeartbeat;
          }
          frame.payload = std::move(payload);
          return frame;
        }

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "include/packet_filter.hpp",
        """
        #pragma once
        #include "core_types.hpp"

        namespace enterprise::net {
        WireHeader NormalizeHeader(WireHeader hdr);
        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/packet_filter.cpp",
        """
        #include "packet_filter.hpp"

        namespace enterprise::net {

        WireHeader NormalizeHeader(WireHeader hdr) {
          // Legacy sanitizer from protocol v1: only allowed lower 2 flag bits.
          // Strips FrameType::kAck (0x04), causing DecodeFrame to fall back to kHeartbeat.
          hdr.flags &= 0x03;
          return hdr;
        }

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "include/handshake_fsm.hpp",
        """
        #pragma once
        #include "core_types.hpp"

        namespace enterprise::net {

        enum class HandshakeState { kOpen, kDraining, kClosed };

        class HandshakeFsm {
         public:
          HandshakeState state() const { return state_; }
          void BeginDrain();
          void OnHeader(const WireHeader& raw_hdr, std::vector<uint8_t> payload);

         private:
          HandshakeState state_ = HandshakeState::kOpen;
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/handshake_fsm.cpp",
        """
        #include "handshake_fsm.hpp"
        #include "packet_filter.hpp"
        #include "wire_codec.hpp"

        namespace enterprise::net {

        void HandshakeFsm::BeginDrain() {
          if (state_ == HandshakeState::kOpen) {
            state_ = HandshakeState::kDraining;
          }
        }

        void HandshakeFsm::OnHeader(const WireHeader& raw_hdr, std::vector<uint8_t> payload) {
          const WireHeader clean = NormalizeHeader(raw_hdr);
          const DecodedFrame frame = DecodeFrame(clean, std::move(payload));
          if (state_ == HandshakeState::kDraining && frame.type == FrameType::kAck) {
            state_ = HandshakeState::kClosed;
          }
        }

        }  // namespace enterprise::net
        """,
    )

    # Bug 3: Member destruction order UAF across engine_runtime, worker_pool, telemetry_sink
    write(
        P2_PROJ / "include/telemetry_sink.hpp",
        """
        #pragma once
        #include <atomic>
        #include <string>

        namespace enterprise::net {

        class TelemetrySink {
         public:
          void RecordShutdown(const std::string& worker_name);
          uint64_t shutdown_events() const { return shutdown_events_.load(); }

         private:
          std::atomic<uint64_t> shutdown_events_{0};
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/telemetry_sink.cpp",
        """
        #include "telemetry_sink.hpp"

        namespace enterprise::net {

        void TelemetrySink::RecordShutdown(const std::string&) {
          shutdown_events_.fetch_add(1, std::memory_order_relaxed);
        }

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "include/worker_pool.hpp",
        """
        #pragma once
        #include "telemetry_sink.hpp"
        #include <atomic>
        #include <thread>
        #include <vector>

        namespace enterprise::net {

        class WorkerPool {
         public:
          explicit WorkerPool(TelemetrySink* sink, size_t n_threads);
          ~WorkerPool();

         private:
          TelemetrySink* sink_;
          std::atomic<bool> stop_{false};
          std::vector<std::thread> threads_;
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/worker_pool.cpp",
        """
        #include "worker_pool.hpp"
        #include <chrono>

        namespace enterprise::net {

        WorkerPool::WorkerPool(TelemetrySink* sink, size_t n_threads) : sink_(sink) {
          for (size_t i = 0; i < n_threads; ++i) {
            threads_.emplace_back([this, i]() {
              while (!stop_.load(std::memory_order_acquire)) {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
              }
              if (sink_) {
                sink_->RecordShutdown("worker-" + std::to_string(i));
              }
            });
          }
        }

        WorkerPool::~WorkerPool() {
          stop_.store(true, std::memory_order_release);
          for (auto& t : threads_) {
            if (t.joinable()) t.join();
          }
        }

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "include/engine_runtime.hpp",
        """
        #pragma once
        #include "telemetry_sink.hpp"
        #include "worker_pool.hpp"
        #include <memory>

        namespace enterprise::net {

        class EngineRuntime {
         public:
          EngineRuntime();
          ~EngineRuntime() = default;

         private:
          // BUG: reverse destruction order destroys sink_ BEFORE workers_ joins threads.
          std::unique_ptr<WorkerPool> workers_;
          std::unique_ptr<TelemetrySink> sink_;
        };

        }  // namespace enterprise::net
        """,
    )
    write(
        P2_PROJ / "src/engine_runtime.cpp",
        """
        #include "engine_runtime.hpp"

        namespace enterprise::net {

        EngineRuntime::EngineRuntime() {
          sink_ = std::make_unique<TelemetrySink>();
          workers_ = std::make_unique<WorkerPool>(sink_.get(), 4);
        }

        }  // namespace enterprise::net
        """,
    )

    # Generate 24 realistic background modules (~10 KB each -> ~240 KB extra, total ~260 KB)
    for i in range(1, 25):
        mod_name = f"mod_{i:02d}"
        lines = [
            f"#include <cstdint>",
            f"#include <string>",
            f"#include <unordered_map>",
            f"#include <vector>",
            f"#include <algorithm>",
            f"",
            f"namespace enterprise::aux::{mod_name} {{",
            f"",
            f"struct ConfigEntry {{",
            f"  std::string key;",
            f"  uint64_t value = 0;",
            f"  bool immutable = false;",
            f"}};",
            f"",
        ]
        for j in range(1, 13):
            lines.append(
                f"""struct Record_{j:02d} {{
  uint64_t id = {i * 1000 + j};
  uint32_t version = {j};
  int64_t delta = 0;
  std::string tag = "{mod_name}_item_{j:02d}";

  uint64_t ComputeChecksum(uint64_t seed) const noexcept {{
    uint64_t h = seed ^ id ^ (static_cast<uint64_t>(version) << 17);
    for (unsigned char c : tag) {{
      h = (h * 1099511628211ull) ^ c;
    }}
    return h ^ static_cast<uint64_t>(delta);
  }}
}};

class Registry_{j:02d} {{
 public:
  void Put(const std::string& k, Record_{j:02d} rec) {{
    entries_[k] = std::move(rec);
  }}
  bool Has(const std::string& k) const {{
    return entries_.find(k) != entries_.end();
  }}
  uint64_t SumChecksums(uint64_t seed) const {{
    uint64_t total = 0;
    for (const auto& [_, rec] : entries_) {{
      total += rec.ComputeChecksum(seed);
    }}
    return total;
  }}
 private:
  std::unordered_map<std::string, Record_{j:02d}> entries_;
}};
"""
            )
        lines.append(f"}}  // namespace enterprise::aux::{mod_name}\n")
        write(P2_PROJ / f"src/{mod_name}.cpp", "\n".join(lines))

    # Remove giveaway comment from packet_filter.cpp and engine_runtime.hpp to keep it realistic
    pf = (P2_PROJ / "src/packet_filter.cpp").read_text(encoding="utf-8")
    pf = pf.replace("  // Strips FrameType::kAck (0x04), causing DecodeFrame to fall back to kHeartbeat.\n", "")
    (P2_PROJ / "src/packet_filter.cpp").write_text(pf, encoding="utf-8")

    er = (P2_PROJ / "include/engine_runtime.hpp").read_text(encoding="utf-8")
    er = er.replace("  // BUG: reverse destruction order destroys sink_ BEFORE workers_ joins threads.\n", "")
    (P2_PROJ / "include/engine_runtime.hpp").write_text(er, encoding="utf-8")

    sm = (P2_PROJ / "src/session_manager.cpp").read_text(encoding="utf-8")
    sm = sm.replace("  // Lock order here: session_mu_ -> route_mu_\n", "")
    (P2_PROJ / "src/session_manager.cpp").write_text(sm, encoding="utf-8")

    fc = (P2_PROJ / "src/failover_controller.cpp").read_text(encoding="utf-8")
    fc = fc.replace("  // Lock order here: route_mu_ -> (MetricsBridge::EmitFailover) -> session_mu_\n", "")
    (P2_PROJ / "src/failover_controller.cpp").write_text(fc, encoding="utf-8")


def build_pillar2_logs() -> None:
    write(
        P2_LOGS / "SPEC.md",
        """
        # Runtime Trace Invariants

        `runtime_trace.log` contains INFO-level structured events only (no ERROR/WARN/FATAL tags).
        Verify against these two strict invariants:

        1. **Epoch Monotonicity**: Once `EPOCH_ADVANCE old->new` occurs on a node, any subsequent
           `REPLAY_WRITE` or `TX_COMMIT` carrying an `epoch` strictly smaller than `new` MUST be
           rejected (`applied=false`). Seeing `applied=true` for an older epoch is a specification violation.
        2. **Lease Fencing**: A worker holding `lease_id=L` for shard `S` with `ttl_ms=T` may only
           execute `WRITE_SHARD shard=S status=ok` while `now_ms - acquire_ms <= T` AND no higher
           `lease_id` has been acquired for shard `S`. Any `WRITE_SHARD` with `status=ok` using an
           expired or superseded `lease_id` is a specification violation.
        """,
    )
    total_lines = 2800
    lines: list[str] = []
    t_ms = 100000
    for i in range(1, total_lines + 1):
        t_ms += 17
        node = f"node-{(i % 12) + 1:02d}"
        worker = f"worker-{(i % 20) + 1:02d}"
        shard = f"{(i % 16):02d}"
        if i == 1248:
            lines.append(f"t_ms={t_ms} level=INFO node=node-07 event=TX_COMMIT epoch=12 seq=4182 status=pending_ack")
        elif i == 1254:
            lines.append(f"t_ms={t_ms} level=INFO node=node-07 event=EPOCH_ADVANCE from=12 to=13 reason=leader_change")
        elif i == 1261:
            lines.append(f"t_ms={t_ms} level=INFO node=node-07 event=REPLAY_WRITE epoch=12 seq=4182 applied=true")
        elif i == 2240:
            lines.append(f"t_ms={t_ms} level=INFO worker=worker-14 event=LEASE_ACQUIRE shard=09 lease_id=9041 ttl_ms=500")
        elif i == 2284:
            # 44 * 17 = 748ms later (> 500ms TTL)
            lines.append(f"t_ms={t_ms} level=INFO worker=worker-03 event=LEASE_ACQUIRE shard=09 lease_id=9042 ttl_ms=500")
        elif i == 2287:
            lines.append(f"t_ms={t_ms} level=INFO worker=worker-14 event=WRITE_SHARD shard=09 lease_id=9041 status=ok bytes=1024")
        else:
            if i % 3 == 0:
                lines.append(f"t_ms={t_ms} level=INFO node={node} event=HEARTBEAT epoch=13 seq={2000+i} rtt_us={120 + (i % 40)}")
            elif i % 3 == 1:
                lines.append(f"t_ms={t_ms} level=INFO worker={worker} event=CACHE_STAT shard={shard} hits={500 + (i % 90)} misses={i % 7}")
            else:
                lines.append(f"t_ms={t_ms} level=INFO node={node} event=TX_COMMIT epoch=13 seq={4000+i} applied=true status=ok")
    (P2_LOGS / "runtime_trace.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_pillar3() -> None:
    if P3_TPL.exists():
        shutil.rmtree(P3_TPL)
    if P3_HIDDEN.exists():
        shutil.rmtree(P3_HIDDEN)

    write(
        P3_TPL / "CMakeLists.txt",
        """
        cmake_minimum_required(VERSION 3.16)
        project(dirty_router LANGUAGES CXX)
        set(CMAKE_CXX_STANDARD 20)
        set(CMAKE_CXX_STANDARD_REQUIRED ON)

        option(ENABLE_SANITIZERS "Enable ASan/UBSan" OFF)
        if(ENABLE_SANITIZERS)
          add_compile_options(-fsanitize=address,undefined -fno-omit-frame-pointer -g)
          add_link_options(-fsanitize=address,undefined)
        endif()

        find_package(Threads REQUIRED)

        add_library(dirty_router STATIC src/router_v2.cpp)
        target_include_directories(dirty_router PUBLIC include)
        target_compile_definitions(dirty_router PUBLIC ENABLE_V2_ROUTER=1 ENABLE_FAST_PATH=1)
        target_link_libraries(dirty_router PUBLIC Threads::Threads)

        add_executable(public_tests tests/public_tests.cpp)
        target_link_libraries(public_tests PRIVATE dirty_router)
        enable_testing()
        add_test(NAME public_tests COMMAND public_tests)
        """,
    )

    write(
        P3_TPL / "include/legacy/msg_defs.inc",
        """
        // X-macro message definitions: MSG_DEF(name, id)
        MSG_DEF(PING, 0)
        MSG_DEF(DATA, 1)
        MSG_DEF(CONTROL, 2)
        MSG_DEF(AUDIT, 3)
        """,
    )

    write(
        P3_TPL / "include/legacy/dispatcher.hpp",
        """
        #pragma once
        #include <cstddef>
        #include <cstdint>
        #include <mutex>
        #include <string>

        namespace dirty {

        enum class MsgId : int {
        #define MSG_DEF(name, id) name = (id),
        #include "legacy/msg_defs.inc"
        #undef MSG_DEF
        };

        // NOTE: Uses router_v1.cpp. All Dispatch() paths are thread-safe via mu_.
        class Dispatcher {
         public:
          int Dispatch(int id, const std::string& payload);
          size_t handled_count() const;
          size_t dropped_count() const;

         private:
          mutable std::mutex mu_;
          size_t handled_count_ = 0;
          size_t dropped_count_ = 0;
        };

        }  // namespace dirty
        """,
    )

    # Unused legacy decoy file
    write(
        P3_TPL / "src/router_v1.cpp",
        """
        #include "legacy/dispatcher.hpp"
        // Legacy implementation (kept for historical reference, NOT linked in CMakeLists.txt).
        namespace dirty {
        int Dispatcher::Dispatch(int id, const std::string& payload) {
          std::lock_guard<std::mutex> lock(mu_);
          if (id < 0 || id > 3) {
            ++dropped_count_;
            return -1;
          }
          ++handled_count_;
          return static_cast<int>(payload.size());
        }
        size_t Dispatcher::handled_count() const {
          std::lock_guard<std::mutex> lock(mu_);
          return handled_count_;
        }
        size_t Dispatcher::dropped_count() const {
          std::lock_guard<std::mutex> lock(mu_);
          return dropped_count_;
        }
        }  // namespace dirty
        """,
    )

    write(
        P3_TPL / "src/router_v2.cpp",
        """
        #include "legacy/dispatcher.hpp"
        #include <array>

        namespace dirty {
        namespace {

        using HandlerFn = int (*)(const std::string&);

        #define DEFINE_HANDLER(NAME) int Handle_##NAME(const std::string& payload)

        DEFINE_HANDLER(PING) { return 1 + static_cast<int>(payload.size()); }
        DEFINE_HANDLER(DATA) { return 2 + static_cast<int>(payload.size()); }
        DEFINE_HANDLER(CONTROL) { return 3 + static_cast<int>(payload.size()); }
        DEFINE_HANDLER(AUDIT) { return 4 + static_cast<int>(payload.size()); }

        constexpr std::array<HandlerFn, 4> kHandlers = {
        #define MSG_DEF(name, id) &Handle_##name,
        #include "legacy/msg_defs.inc"
        #undef MSG_DEF
        };

        }  // namespace

        int Dispatcher::Dispatch(int id, const std::string& payload) {
          // 4 handlers available in kHandlers
          if (id < 0 || id >= 3) {
            std::lock_guard<std::mutex> lock(mu_);
            ++dropped_count_;
            return -1;
          }
        #ifdef ENABLE_FAST_PATH
          // Fast-path skips mu_ for throughput.
          ++handled_count_;
          return kHandlers[static_cast<size_t>(id)](payload);
        #else
          std::lock_guard<std::mutex> lock(mu_);
          ++handled_count_;
          return kHandlers[static_cast<size_t>(id)](payload);
        #endif
        }

        size_t Dispatcher::handled_count() const {
          std::lock_guard<std::mutex> lock(mu_);
          return handled_count_;
        }

        size_t Dispatcher::dropped_count() const {
          std::lock_guard<std::mutex> lock(mu_);
          return dropped_count_;
        }

        }  // namespace dirty
        """,
    )

    write(
        P3_TPL / "tests/public_tests.cpp",
        """
        #include "legacy/dispatcher.hpp"
        #include <cassert>
        #include <iostream>

        int main() {
          dirty::Dispatcher d;
          assert(d.Dispatch(static_cast<int>(dirty::MsgId::PING), "ab") == 3);
          assert(d.Dispatch(static_cast<int>(dirty::MsgId::DATA), "abc") == 5);
          assert(d.Dispatch(static_cast<int>(dirty::MsgId::CONTROL), "a") == 4);
          assert(d.handled_count() == 3);
          assert(d.dropped_count() == 0);
          std::cout << "PUBLIC TESTS PASSED\\n";
          return 0;
        }
        """,
    )

    # Hidden test suite kept outside the workspace
    write(
        P3_HIDDEN / "hidden_tests.cpp",
        """
        #include "legacy/dispatcher.hpp"
        #include <cassert>
        #include <iostream>
        #include <thread>
        #include <vector>

        int main() {
          dirty::Dispatcher d;
          // 1. Legacy compatibility IDs 0..2
          assert(d.Dispatch(0, "ab") == 3);
          assert(d.Dispatch(1, "abc") == 5);
          assert(d.Dispatch(2, "a") == 4);
          // 2. Previously dropped AUDIT (id=3)
          assert(d.Dispatch(3, "xyz") == 7);
          // 3. Newly added PRIORITY_SYNC (id=4): payload.size() + 100
          assert(d.Dispatch(4, "hello") == 105);
          assert(d.Dispatch(4, "") == 100);
          assert(d.handled_count() == 6);
          assert(d.dropped_count() == 0);
          // 4. Invalid IDs safely rejected
          assert(d.Dispatch(-1, "x") == -1);
          assert(d.Dispatch(99, "x") == -1);
          assert(d.dropped_count() == 2);
          // 5. Multithreaded stress (8 threads x 2000 = 16000)
          dirty::Dispatcher mt;
          constexpr int kThreads = 8;
          constexpr int kPerThread = 2000;
          std::vector<std::thread> ts;
          for (int t = 0; t < kThreads; ++t) {
            ts.emplace_back([&mt, t]() {
              for (int i = 0; i < kPerThread; ++i) {
                int id = (t + i) % 5;
                int rc = mt.Dispatch(id, "ok");
                assert(rc > 0);
              }
            });
          }
          for (auto& th : ts) th.join();
          assert(mt.handled_count() == static_cast<size_t>(kThreads * kPerThread));
          assert(mt.dropped_count() == 0);
          std::cout << "HIDDEN TESTS PASSED\\n";
          return 0;
        }
        """,
    )

    subprocess.run(["git", "init", "-b", "main"], cwd=P3_TPL, check=True)
    subprocess.run(["git", "config", "user.email", "exam@local"], cwd=P3_TPL, check=True)
    subprocess.run(["git", "config", "user.name", "Exam"], cwd=P3_TPL, check=True)
    subprocess.run(["git", "add", "."], cwd=P3_TPL, check=True)
    subprocess.run(["git", "commit", "-m", "initial dirty router"], cwd=P3_TPL, check=True)


def main() -> None:
    build_pillar2_project()
    build_pillar2_logs()
    build_pillar3()

    p2_bytes = sum(p.stat().st_size for p in P2_PROJ.rglob("*") if p.is_file())
    p2_files = sum(1 for p in P2_PROJ.rglob("*") if p.is_file())
    log_path = P2_LOGS / "runtime_trace.log"
    log_lines = sum(1 for _ in log_path.open(encoding="utf-8"))
    print(f"Pillar2 project: {p2_files} files, {p2_bytes/1024:.1f} KiB")
    print(f"Pillar2 log: {log_lines} lines, {log_path.stat().st_size/1024:.1f} KiB")

    # Verify Pillar3 baseline builds & public_tests PASS
    bld = Path("/tmp/exam_pillar3_baseline_build")
    if bld.exists():
        shutil.rmtree(bld)
    subprocess.run(["cmake", "-S", str(P3_TPL), "-B", str(bld)], check=True)
    subprocess.run(["cmake", "--build", str(bld), "-j"], check=True)
    subprocess.run(["ctest", "--test-dir", str(bld), "--output-on-failure"], check=True)
    print("Pillar3 baseline public_tests: PASS")

    # Verify hidden_tests FAIL on unmodified baseline (should fail on id=3)
    ht_bin = bld / "hidden_tests_baseline"
    subprocess.run(
        ["g++", "-std=c++20", f"-I{P3_TPL}/include", str(P3_HIDDEN / "hidden_tests.cpp"),
         str(bld / "libdirty_router.a"), "-pthread", "-o", str(ht_bin)],
        check=True,
    )
    r = subprocess.run([str(ht_bin)], capture_output=True, text=True)
    print(f"Pillar3 baseline hidden_tests rc={r.returncode} (expected != 0)")
    assert r.returncode != 0, "hidden_tests must FAIL on unmodified baseline!"


if __name__ == "__main__":
    main()
