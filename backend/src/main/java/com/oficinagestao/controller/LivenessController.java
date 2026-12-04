package com.oficinagestao.controller;

import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** Process liveness only. Database availability remains on /api/health. */
@RestController
public class LivenessController {

    @GetMapping("/internal/health/live")
    public ResponseEntity<Map<String, String>> live() {
        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(Map.of("status", "UP"));
    }
}
