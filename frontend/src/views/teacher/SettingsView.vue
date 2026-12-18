<script setup>
import AppLayout from '../../components/layout/AppLayout.vue'
import TeacherAccountPage from '../../components/account/TeacherAccountPage.vue'
// /teacher/settings is a compatibility entry to the same account editor as /account/profile.
</script>

<template>
  <AppLayout content-mode="form">
    <TeacherAccountPage />
  </AppLayout>
</template>
