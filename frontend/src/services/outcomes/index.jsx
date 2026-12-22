import axios from 'axios';

/** Totals for a period and the equal one before it. */
export const getOutcomes = async (params) => (await axios.get('/api/outcomes/', { params })).data;

/** Saves the same totals as a file. The server builds it, so it is the same
    file a script would get from the API. */
export const downloadOutcomes = async (params, format) => {
  const response = await axios.get('/api/outcomes/export/', { params: { ...params, format }, responseType: 'blob' });
  const name = /filename="([^"]+)"/.exec(response.headers['content-disposition'] || '')?.[1] || `abusebox-outcomes.${format}`;
  const url = URL.createObjectURL(response.data);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
};
