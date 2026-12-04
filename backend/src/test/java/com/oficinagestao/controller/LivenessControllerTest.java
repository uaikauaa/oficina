package com.oficinagestao.controller;

import com.oficinagestao.repository.UsuarioRepository;
import com.oficinagestao.security.JwtService;
import jakarta.servlet.http.Cookie;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;

import javax.sql.DataSource;

import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.head;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class LivenessControllerTest {
    @Autowired MockMvc mvc;
    @MockitoSpyBean DataSource dataSource;
    @MockitoSpyBean JwtService jwtService;
    @MockitoSpyBean UsuarioRepository users;

    @Test
    void livenessDoesNotTouchDatabaseOrAuthenticationEvenWithCredentialsPresent() throws Exception {
        clearInvocations(dataSource, jwtService, users);
        mvc.perform(get("/internal/health/live")
                        .header("Authorization", "Bearer synthetic-invalid-token")
                        .cookie(new Cookie("access_token", "synthetic-invalid-token")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("UP"))
                .andExpect(jsonPath("$.database").doesNotExist())
                .andExpect(header().string("Cache-Control", "no-store"));
        verifyNoInteractions(dataSource, jwtService, users);

        for (var request : java.util.List.of(
                get(java.net.URI.create("/internal/health/%6cive")),
                get("/workshop/internal/health/live").contextPath("/workshop"))) {
            clearInvocations(dataSource, jwtService, users);
            mvc.perform(request.header("Authorization", "Bearer synthetic-invalid-token"))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.status").value("UP"));
            verifyNoInteractions(dataSource, jwtService, users);
        }
    }

    @Test
    void onlyExactGetIsPublicAndOtherInternalPathsStayProtected() throws Exception {
        mvc.perform(get("/internal/health/live/extra")).andExpect(status().isUnauthorized());
        mvc.perform(post("/internal/health/live")).andExpect(status().isUnauthorized());
        mvc.perform(head("/internal/health/live")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/clientes")).andExpect(status().isUnauthorized());
    }
}
