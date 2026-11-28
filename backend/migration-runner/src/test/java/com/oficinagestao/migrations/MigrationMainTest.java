package com.oficinagestao.migrations;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertThrows;

class MigrationMainTest {
    @Test
    void cloudRequiresVerifiedTls() {
        assertDoesNotThrow(() -> MigrationMain.requireVerifiedTls(
                "jdbc:postgresql://db.example.invalid/oficina?sslmode=verify-full"));
        assertThrows(IllegalArgumentException.class, () -> MigrationMain.requireVerifiedTls(
                "jdbc:postgresql://db.example.invalid/oficina?sslmode=require"));
        assertThrows(IllegalArgumentException.class, () -> MigrationMain.requireVerifiedTls(
                "jdbc:postgresql://db.example.invalid/oficina"));
        assertThrows(IllegalArgumentException.class, () -> MigrationMain.requireVerifiedTls(
                "jdbc:postgresql://db.example.invalid/oficina?sslmode=verify-full&sslmode=disable"));
        assertThrows(IllegalArgumentException.class, () -> MigrationMain.requireVerifiedTls(
                "jdbc:postgresql://user:secret@db.example.invalid/oficina?sslmode=verify-full"));
        assertThrows(IllegalArgumentException.class, () -> MigrationMain.requireVerifiedTls(
                "jdbc:postgresql://db.example.invalid/oficina?sslmode=verify-full&password=hidden"));
    }

    @Test
    void syntheticModeRequiresIdentifiedDatabaseHostAndName() {
        assertDoesNotThrow(() -> MigrationMain.requireSyntheticDestination(
                "jdbc:postgresql://oficina-test-pg-c1:5432/oficina_test_c1"));
        assertThrows(IllegalArgumentException.class, () -> MigrationMain.requireSyntheticDestination(
                "jdbc:postgresql://db.example.invalid/oficina_test_c1"));
        assertThrows(IllegalArgumentException.class, () -> MigrationMain.requireSyntheticDestination(
                "jdbc:postgresql://oficina-test-pg-c1:5432/neondb"));
    }
}
