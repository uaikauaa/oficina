package com.oficinagestao.controller;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class HealthControllerUnitTest {

    @Mock
    private DataSource dataSource;

    @Mock
    private Connection connection;

    @InjectMocks
    private HealthController healthController;

    @Test
    @DisplayName("PROD001-06: Deve retornar 200 OK com status UP e database UP quando banco estiver saudável")
    void shouldReturnUpWhenDatabaseHealthy() throws SQLException {
        when(dataSource.getConnection()).thenReturn(connection);
        when(connection.isValid(2)).thenReturn(true);

        ResponseEntity<Map<String, String>> response = healthController.health();

        assertEquals(HttpStatus.OK, response.getStatusCode());
        assertNotNull(response.getBody());
        assertEquals("UP", response.getBody().get("status"));
        assertEquals("UP", response.getBody().get("database"));
    }

    @Test
    @DisplayName("PROD001-06: Deve retornar 503 SERVICE UNAVAILABLE com status DOWN quando conexão com banco falhar")
    void shouldReturnDownWhenDatabaseFails() throws SQLException {
        when(dataSource.getConnection()).thenThrow(new SQLException("Connection refused"));

        ResponseEntity<Map<String, String>> response = healthController.health();

        assertEquals(HttpStatus.SERVICE_UNAVAILABLE, response.getStatusCode());
        assertNotNull(response.getBody());
        assertEquals("DOWN", response.getBody().get("status"));
        assertEquals("DOWN", response.getBody().get("database"));
    }

    @Test
    @DisplayName("PROD001-06: Deve retornar 503 SERVICE UNAVAILABLE quando conexão responder isValid=false")
    void shouldReturnDownWhenConnectionInvalid() throws SQLException {
        when(dataSource.getConnection()).thenReturn(connection);
        when(connection.isValid(2)).thenReturn(false);

        ResponseEntity<Map<String, String>> response = healthController.health();

        assertEquals(HttpStatus.SERVICE_UNAVAILABLE, response.getStatusCode());
        assertNotNull(response.getBody());
        assertEquals("DOWN", response.getBody().get("status"));
        assertEquals("DOWN", response.getBody().get("database"));
    }

    @Test
    void concurrentProbesDoNotCreateADatabaseConnectionStampede() throws Exception {
        when(dataSource.getConnection()).thenReturn(connection);
        when(connection.isValid(2)).thenReturn(true);
        try (var executor = java.util.concurrent.Executors.newFixedThreadPool(4)) {
            var tasks = new java.util.ArrayList<java.util.concurrent.Callable<HttpStatus>>();
            for (int i = 0; i < 16; i++) tasks.add(() -> (HttpStatus) healthController.health().getStatusCode());
            for (var future : executor.invokeAll(tasks)) assertEquals(HttpStatus.OK, future.get());
        }
        verify(dataSource, times(1)).getConnection();
    }

    @Test
    void databaseRecoveryIsVisibleAfterExistingCacheExpires() throws Exception {
        when(dataSource.getConnection()).thenThrow(new SQLException("synthetic outage")).thenReturn(connection);
        when(connection.isValid(2)).thenReturn(true);

        assertEquals(HttpStatus.SERVICE_UNAVAILABLE, healthController.health().getStatusCode());
        assertEquals(HttpStatus.SERVICE_UNAVAILABLE, healthController.health().getStatusCode());
        verify(dataSource, times(1)).getConnection();

        var sampledAt = HealthController.class.getDeclaredField("sampledAt");
        sampledAt.setAccessible(true);
        sampledAt.setLong(healthController, System.nanoTime() - java.time.Duration.ofSeconds(4).toNanos());
        assertEquals(HttpStatus.OK, healthController.health().getStatusCode());
        verify(dataSource, times(2)).getConnection();
    }
}
